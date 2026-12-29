"""Process yellow taxi data, one run per day.

python pipeline.py YYYY-MM-DD              one day
python pipeline.py YYYY-MM-DD YYYY-MM-DD   every day in the range, inclusive
python pipeline.py tune|test|april         the fault scenarios in that set
"""
import json
import sys
import time
from datetime import date, timedelta
from functools import reduce
from operator import or_
from pathlib import Path

import psycopg2
from psycopg2.extras import execute_values
from pyspark.sql import SparkSession, functions as F

RAW_DIR = "/data/raw"
SCENARIO_DIR = "/data/scenarios"
CLEAN = "clean"
MAX_MILES = 200  # longer trips are meter errors (e.g. 15,015 miles for $13.82)


def get_spark():
    spark = (
        SparkSession.builder.master("local[4]").appName("datapilot")
        .config("spark.driver.memory", "1g")
        .config("spark.sql.shuffle.partitions", "4")
        .config("spark.ui.enabled", "false")
        .getOrCreate()
    )
    spark.sparkContext.setLogLevel("ERROR")
    return spark


# Columns the metrics need. If one is absent it is treated as all null, so the
# run completes and the schema snapshot shows what actually arrived.
REQUIRED = {"tpep_pickup_datetime": "timestamp_ntz", "tpep_dropoff_datetime": "timestamp_ntz",
            "fare_amount": "double", "trip_distance": "double"}


def read_month(spark, day, scenario=CLEAN):
    folder = RAW_DIR if scenario == CLEAN else f"{SCENARIO_DIR}/{scenario}"
    return spark.read.parquet(f"{folder}/yellow_tripdata_{day:%Y-%m}.parquet")


def add_required(df):
    present = {c.lower() for c in df.columns}  # Spark ignores case in column names
    return df.withColumns({c: F.lit(None).cast(t) for c, t in REQUIRED.items() if c not in present})


def picked_up(start, end):
    """Pickup in [start, end). Literals are timestamp_ntz like the column, so no
    time zone shifts the day."""
    pickup = F.col("tpep_pickup_datetime")
    return ((pickup >= F.lit(str(start)).cast("timestamp_ntz"))
            & (pickup < F.lit(str(end)).cast("timestamp_ntz")))


def broken_rules():
    """Cleaning rules besides duplicates: {name: condition true for a bad row}."""
    fare, miles = F.col("fare_amount"), F.col("trip_distance")
    pickup, dropoff = F.col("tpep_pickup_datetime"), F.col("tpep_dropoff_datetime")
    return {
        "fare_not_positive": fare.isNull() | (fare <= 0),
        "distance_not_positive": miles.isNull() | (miles <= 0),
        "distance_over_max": F.coalesce(miles > MAX_MILES, F.lit(False)),
        "dropoff_not_after_pickup": dropoff.isNull() | (dropoff <= pickup),
    }


def compute(spark, day, scenario=CLEAN):
    started = time.monotonic()
    source = read_month(spark, day, scenario)
    raw = add_required(source).where(picked_up(day, day + timedelta(days=1))).cache()
    rules = broken_rules()
    r = raw.agg(
        F.count("*").alias("rows"),
        F.avg("fare_amount").alias("mean_fare"),
        F.median("fare_amount").alias("median_fare"),
        F.avg("trip_distance").alias("mean_distance"),
        F.median("trip_distance").alias("median_distance"),
        *[F.count_if(bad).alias(name) for name, bad in rules.items()],
        *[F.count_if(F.col(c).isNull()).alias(f"null_{c}") for c in source.columns],
    ).first()
    rows = r["rows"]

    def pct(part, whole):
        return 100 * part / whole if whole else None

    unique = raw.dropDuplicates().cache()
    duplicates = rows - unique.count()
    cleaned = unique.where(~reduce(or_, rules.values()))
    stats = [F.count("*"), F.avg("fare_amount"), F.avg("trip_distance")]
    clean_rows, clean_mean_fare, clean_mean_distance = cleaned.agg(*stats).first()
    hourly = cleaned.groupBy(F.hour("tpep_pickup_datetime")).agg(*stats).collect()
    unique.unpersist()
    raw.unpersist()

    schema = [(i, f.name, f.dataType.simpleString(), pct(r[f"null_{f.name}"], rows))
              for i, f in enumerate(source.schema, 1)]
    summary = {
        "raw_rows": rows,
        "raw_null_pct": pct(sum(r[f"null_{c}"] for c in source.columns),
                            rows * len(source.columns)),
        "raw_mean_fare": r["mean_fare"],
        "raw_median_fare": r["median_fare"],
        "raw_mean_distance": r["mean_distance"],
        "raw_median_distance": r["median_distance"],
        "raw_invalid_rows": rows - clean_rows,
        "raw_invalid_pct": pct(rows - clean_rows, rows),
        "raw_duplicates": duplicates,
        **{f"raw_{name}": r[name] for name in rules},
        "clean_rows": clean_rows,
        "clean_mean_fare": clean_mean_fare,
        "clean_mean_distance": clean_mean_distance,
        "load_seconds": time.monotonic() - started,
    }
    return summary, hourly, schema


def save(conn, day, summary, hourly, schema, scenario=CLEAN):
    """Replace the day's results in one transaction, so re-runs never duplicate."""
    with conn, conn.cursor() as cur:
        for table in ("daily_summary", "hourly_aggregates", "schema_snapshot"):
            cur.execute(f"DELETE FROM {table} WHERE scenario_id = %s AND run_date = %s", (scenario, day))
        execute_values(cur, f"INSERT INTO daily_summary (scenario_id, run_date, {', '.join(summary)}) "
                       "VALUES %s", [(scenario, day, *summary.values())])
        execute_values(cur, """INSERT INTO hourly_aggregates (scenario_id, run_date, hour, clean_rows,
            clean_mean_fare, clean_mean_distance) VALUES %s""", [(scenario, day, *h) for h in hourly])
        execute_values(cur, """INSERT INTO schema_snapshot (scenario_id, run_date, position,
            column_name, data_type, raw_null_pct) VALUES %s""", [(scenario, day, *c) for c in schema])


def finish_log(conn, run_id, status, message):
    with conn, conn.cursor() as cur:
        cur.execute("""UPDATE run_logs SET status = %s, message = %s,
            finished_at = clock_timestamp() WHERE run_id = %s""", (status, message, run_id))


def connect():
    """Connect using the PG* variables and create any table that is not there yet."""
    conn = psycopg2.connect("")
    with conn, conn.cursor() as cur:
        cur.execute(Path(__file__).with_name("schema.sql").read_text())
    return conn


def run(day, scenario=CLEAN):
    conn = connect()
    try:
        with conn, conn.cursor() as cur:
            cur.execute("INSERT INTO run_logs (scenario_id, run_date, status) "
                        "VALUES (%s, %s, 'running') RETURNING run_id", (scenario, day))
            run_id = cur.fetchone()[0]
        try:
            summary, hourly, schema = compute(get_spark(), day, scenario)
            save(conn, day, summary, hourly, schema, scenario)
        except Exception as exc:
            finish_log(conn, run_id, "failed", str(exc)[:2000])
            raise
        message = f"{summary['raw_rows']} raw rows, {summary['clean_rows']} after cleaning"
        finish_log(conn, run_id, "success", message)
        print(f"run {run_id} {scenario} {day}: success, {message}")
    finally:
        conn.close()


def count_outside_month(spark, day):
    """Trips in the month's file whose pickup is not in that month (never processed)."""
    first = day.replace(day=1)
    following = (first + timedelta(days=31)).replace(day=1)
    pickup_ok = F.coalesce(picked_up(first, following), F.lit(False))
    return read_month(spark, day).where(~pickup_ok).count()


def run_range(start, end):
    """Run every day in one Spark session. Returns {day: error} for failed days."""
    started = time.monotonic()
    days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
    failed = {}
    for day in days:
        try:
            run(day)
        except Exception as exc:  # run() has logged it; carry on with the next day
            failed[day] = str(exc).splitlines()[0][:200]
            print(f"{day}: FAILED, {failed[day]}")
    for month in sorted({d.replace(day=1) for d in days}):
        try:
            print(f"{month:%Y-%m}: ignored {count_outside_month(get_spark(), month)} "
                  "trips with a pickup outside the file's month")
        except Exception as exc:
            print(f"{month:%Y-%m}: outside-month count unavailable, {str(exc).splitlines()[0][:200]}")
    print(f"{len(days) - len(failed)} of {len(days)} days succeeded "
          f"in {time.monotonic() - started:.1f}s")
    return failed


def load_manifest(name):
    """{scenario_id: day} for the "tune", "test" or "april" set."""
    text = Path(SCENARIO_DIR, f"{name}.json").read_text()
    return {s: date.fromisoformat(d) for s, d in json.loads(text).items()}


def run_scenarios(name):
    """Run every scenario in a set. Returns {scenario_id: error} for failures."""
    failed = {}
    for scenario, day in load_manifest(name).items():
        try:
            run(day, scenario)
        except Exception as exc:  # run() has logged it
            failed[scenario] = str(exc).splitlines()[0][:200]
            print(f"{scenario}: FAILED, {failed[scenario]}")
    return failed


if __name__ == "__main__":
    if sys.argv[1:] in (["tune"], ["test"], ["april"]):
        sys.exit(1 if run_scenarios(sys.argv[1]) else 0)
    if len(sys.argv) not in (2, 3):
        sys.exit(__doc__)
    first, last = date.fromisoformat(sys.argv[1]), date.fromisoformat(sys.argv[-1])
    if last < first:
        sys.exit("The end date is before the start date.")
    sys.exit(1 if run_range(first, last) else 0)
