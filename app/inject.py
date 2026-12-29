"""Make fault scenarios from copies of real days: python inject.py tune|test|april

Raw files are only read. Each scenario gets a copy of one day in SCENARIO_DIR
and simulated ingestion logs in PostgreSQL. The true labels are written to
LABEL_DIR, which only evaluate.py reads.
"""
import json
import random
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq
from psycopg2.extras import execute_values

import pipeline

LABEL_DIR = "/data/evaluation"
SETS = {  # name: (first day, last day, seed)
    "tune": (date(2024, 2, 16), date(2024, 2, 29), 7),
    "test": (date(2024, 3, 1), date(2024, 3, 31), 2024),
    "april": (date(2024, 4, 1), date(2024, 4, 30), 4404),
}
SEVERITIES = (1, 2, 3, 4)  # subtle to obvious
# Share of the day's rows affected at each severity.
SHARE = {
    "missing_rows": (0.05, 0.15, 0.35, 0.70),
    "duplicates": (0.005, 0.02, 0.10, 0.40),
    "nulls": (0.02, 0.10, 0.30, 0.80),
    "wrong_values": (0.05, 0.20, 0.50, 1.00),
}
# Renames go from a change of case to losing a column the pipeline depends on.
RENAMES = (
    (("Airport_fee", "airport_fee"), ("store_and_fwd_flag", "Store_And_Fwd_Flag")),
    (("RatecodeID", "rate_code"), ("congestion_surcharge", "congestion_fee"),
     ("payment_type", "pay_type")),
    (("fare_amount", "fare"), ("trip_distance", "trip_miles")),
    (("tpep_pickup_datetime", "pickup_at"), ("tpep_dropoff_datetime", "dropoff_at")),
)
FAULTS = ("missing_rows", "renamed_column", "duplicates", "nulls", "wrong_values")
NULL_COLUMNS = ("fare_amount", "trip_distance", "passenger_count", "PULocationID",
                "payment_type", "total_amount")
# Unit mix-ups: miles sent as kilometres, US dollars sent as Canadian dollars.
UNIT_ERRORS = {"trip_distance": (1.609, "distance_unit=km, currency=USD"),
               "fare_amount": (1.36, "distance_unit=mi, currency=CAD")}
NORMAL_UNITS = "distance_unit=mi, currency=USD"
PARTS = 12


def replace(table, column, values):
    i = table.schema.get_field_index(column)
    return table.set_column(i, table.schema.field(i), values)


def inject(table, fault, severity, rng):
    """Return (faulty copy, changed column or None, log clues)."""
    n = table.num_rows
    part = rng.randint(1, PARTS)
    if fault == "renamed_column":
        old, new = rng.choice(RENAMES[severity - 1])
        names = [new if c == old else c for c in table.schema.names]
        return table.rename_columns(names), old, []

    size = round(n * SHARE[fault][severity - 1])
    start = rng.randint(0, n - size)
    if fault == "missing_rows":
        kept = pa.concat_tables([table.slice(0, start), table.slice(start + size)])
        return kept, None, [("WARN", f"part {part} of {PARTS}: connection reset on attempt 3 of 3, "
                                     "continuing with the next part")]
    if fault == "duplicates":
        return pa.concat_tables([table, table.slice(start, size)]), None, [
            ("WARN", f"part {part} of {PARTS}: no acknowledgement within 30 s, sent again")]

    hit = np.zeros(n, dtype=bool)
    if fault == "nulls":
        column = rng.choice(NULL_COLUMNS)
        hit[rng.sample(range(n), size)] = True
        values = table[column].combine_chunks()
        changed = pc.if_else(pa.array(hit), pa.scalar(None, values.type), values)
        return replace(table, column, changed), column, [
            ("WARN", f"{column}: parser rejected {size} of {n} values")]
    if fault == "wrong_values":
        column = rng.choice(sorted(UNIT_ERRORS))
        factor, units = UNIT_ERRORS[column]
        hit[start:start + size] = True
        values = table[column].combine_chunks()
        changed = pc.if_else(pa.array(hit), pc.multiply(values, factor), values)
        return replace(table, column, changed), column, [
            ("INFO", f"feed settings changed during export: {units} for {size} of {n} rows")]
    raise ValueError(fault)


def build_log(day, source_rows, received_rows, header, clues, rng):
    """[(time, level, message)]. Every run can get harmless warnings, faulty or not."""
    harmless = [
        f"part {rng.randint(1, PARTS)} of {PARTS}: slow response ({rng.uniform(3, 9):.1f} s), completed",
        f"part {rng.randint(1, PARTS)} of {PARTS}: attempt 1 timed out, attempt 2 completed",
        f"staging disk {rng.randint(75, 88)}% used",
        f"clock offset from source is {rng.randint(80, 400)} ms",
        "option 'legacy_checksum' is deprecated and will be removed in a later release",
    ]
    warnings = [("WARN", m) for m in rng.sample(harmless, rng.choice((0, 1, 1, 2)))]
    middle = warnings + clues
    rng.shuffle(middle)
    lines = [
        ("INFO", f"export for {day} opened"),
        ("INFO", f"feed settings: {NORMAL_UNITS}"),
        ("INFO", f"source header: {', '.join(header)}"),
        ("INFO", f"source count: {source_rows} rows in {PARTS} parts"),
        *middle,
        ("INFO", f"received count: {received_rows} rows"),
        ("INFO", "file handed to daily processing"),
    ]
    clock = datetime(day.year, day.month, day.day, 2) + timedelta(days=1, seconds=rng.randint(0, 900))
    log = []
    for level, message in lines:
        log.append((clock, level, message))
        clock += timedelta(seconds=rng.randint(2, 45))
    return log


def save_log(conn, scenario, day, log):
    with conn, conn.cursor() as cur:
        cur.execute("DELETE FROM ingest_logs WHERE scenario_id = %s AND run_date = %s", (scenario, day))
        execute_values(cur, "INSERT INTO ingest_logs VALUES %s",
                       [(scenario, day, i, *line) for i, line in enumerate(log, 1)])


def save_clean_logs(conn):
    with conn, conn.cursor() as cur:
        cur.execute("""SELECT d.run_date, d.raw_rows, array_agg(s.column_name ORDER BY s.position)
            FROM daily_summary d JOIN schema_snapshot s USING (scenario_id, run_date)
            WHERE scenario_id = 'clean' GROUP BY 1, 2 ORDER BY 1""")
        days = cur.fetchall()
    for day, rows, header in days:
        rng = random.Random(f"clean {day}")
        save_log(conn, pipeline.CLEAN, day, build_log(day, rows, rows, header, [], rng))


def plan(name):
    """[(scenario_id, day, fault, severity)], in an order that hides the fault."""
    first, last, seed = SETS[name]
    rng = random.Random(seed)
    cases = [(f, s) for f in FAULTS for s in SEVERITIES]
    rng.shuffle(cases)
    all_days = [first + timedelta(days=i) for i in range((last - first).days + 1)]
    days = []
    while len(days) < len(cases):  # February has only 14 days, so some repeat
        days += rng.sample(all_days, min(len(all_days), len(cases) - len(days)))
    return [(f"{name}-{i:02}", day, f, s) for i, (day, (f, s)) in enumerate(zip(days, cases), 1)]


def read_day(day):
    start = datetime(day.year, day.month, day.day)
    pickup = pc.field("tpep_pickup_datetime")
    return pq.read_table(f"{pipeline.RAW_DIR}/yellow_tripdata_{day:%Y-%m}.parquet",
                         filters=(pickup >= start) & (pickup < start + timedelta(days=1)))


def make_set(name, conn):
    manifest, labels = {}, {}
    for scenario, day, fault, severity in plan(name):
        rng = random.Random(f"{SETS[name][2]} {scenario}")
        original = read_day(day)
        faulty, column, clues = inject(original, fault, severity, rng)
        folder = Path(pipeline.SCENARIO_DIR, scenario)
        folder.mkdir(parents=True, exist_ok=True)
        pq.write_table(faulty, folder / f"yellow_tripdata_{day:%Y-%m}.parquet")
        save_log(conn, scenario, day, build_log(day, original.num_rows, faulty.num_rows,
                                                faulty.schema.names, clues, rng))
        manifest[scenario] = str(day)
        labels[scenario] = {"fault": fault, "severity": severity, "column": column}
    Path(pipeline.SCENARIO_DIR, f"{name}.json").write_text(json.dumps(manifest, indent=1))
    Path(LABEL_DIR, f"labels_{name}.json").write_text(json.dumps(labels, indent=1))


if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in SETS:
        sys.exit(__doc__)
    conn = pipeline.connect()
    save_clean_logs(conn)
    make_set(sys.argv[1], conn)
    print(f"{sys.argv[1]}: 20 scenarios written")
