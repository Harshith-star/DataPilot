"""A small handmade file with answers worked out by hand."""
from datetime import date, datetime, timedelta

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

import pipeline

DAY = date(2024, 2, 1)
PICKUP = datetime(2024, 2, 1, 8)
OK = timedelta(minutes=10)

# (fare, distance, trip duration, passengers); None = null
ROWS = [
    (10.0, 2.0, OK, None),    # good
    (20.0, 4.0, OK, 1),       # good
    (600.0, 200.0, OK, 1),    # good: exactly 200 miles is allowed
    (10.0, 2.0, OK, None),    # duplicate of the first row (null included)
    (10.0, 2.0, OK, None),    # duplicate again
    (0.0, 1.0, OK, 1),        # fare
    (-5.0, 1.0, OK, 1),       # fare
    (None, 1.0, OK, 1),       # fare
    (-3.0, 0.0, OK, 1),       # fare AND distance: two rules, one invalid row
    (10.0, 0.0, OK, 1),       # distance
    (10.0, None, OK, 1),      # distance
    (10.0, 200.5, OK, 1),     # too far
    (10.0, 3.0, timedelta(0), 1),           # drop-off equals pickup
    (10.0, 3.0, timedelta(seconds=-1), 1),  # drop-off before pickup
    (10.0, 3.0, timedelta(hours=-1), 1),
    (10.0, 3.0, timedelta(days=-1), 1),
    (10.0, 3.0, None, 1),                   # no drop-off
]


def write_february(folder, extra_pickups=()):
    rows = [(PICKUP, None if d is None else PICKUP + d, f, m, p) for f, m, d, p in ROWS]
    rows += [(t, t + OK, 10.0, 2.0, 1) for t in extra_pickups]
    names = ["tpep_pickup_datetime", "tpep_dropoff_datetime", "fare_amount", "trip_distance",
             "passenger_count"]
    types = [pa.timestamp("us"), pa.timestamp("us"), pa.float64(), pa.float64(), pa.int64()]
    columns = [pa.array(c, t) for c, t in zip(zip(*rows), types)]
    pq.write_table(pa.table(columns, names=names), folder / "yellow_tripdata_2024-02.parquet")


def test_known_answers(db, tmp_path, monkeypatch):
    write_february(tmp_path)
    monkeypatch.setattr(pipeline, "RAW_DIR", str(tmp_path))
    pipeline.run(DAY)

    expected = {
        "raw_rows": 17, "clean_rows": 3, "raw_invalid_rows": 14, "raw_invalid_pct": 1400 / 17,
        "raw_duplicates": 2, "raw_fare_not_positive": 4, "raw_distance_not_positive": 3,
        "raw_distance_over_max": 1, "raw_dropoff_not_after_pickup": 5,
        "raw_null_pct": 600 / 85,
        "raw_mean_fare": 722 / 16, "raw_median_fare": 10,
        "raw_mean_distance": 428.5 / 16, "raw_median_distance": 2.5,
        "clean_mean_fare": 210, "clean_mean_distance": 206 / 3,
    }
    db.execute(f"SELECT {', '.join(expected)} FROM daily_summary")
    assert dict(zip(expected, db.fetchone())) == pytest.approx(expected)

    db.execute("SELECT column_name, raw_null_pct FROM schema_snapshot")
    assert dict(db.fetchall()) == pytest.approx({
        "tpep_pickup_datetime": 0, "tpep_dropoff_datetime": 100 / 17, "fare_amount": 100 / 17,
        "trip_distance": 100 / 17, "passenger_count": 300 / 17})


def test_range_logs_failure_and_continues(db, tmp_path, monkeypatch, capsys):
    # No January file, so 31 January fails. The February file also holds two
    # trips from other months, which must be ignored.
    write_february(tmp_path, [datetime(2024, 1, 31, 23, 59, 59), datetime(2024, 2, 1, 23, 59, 59),
                              datetime(2024, 2, 2), datetime(2024, 3, 1)])
    monkeypatch.setattr(pipeline, "RAW_DIR", str(tmp_path))
    failed = pipeline.run_range(date(2024, 1, 31), date(2024, 2, 2))

    assert list(failed) == [date(2024, 1, 31)]
    assert "2024-02: ignored 2 trips" in capsys.readouterr().out
    db.execute("SELECT run_date, status FROM run_logs ORDER BY run_id")
    assert db.fetchall() == [(date(2024, 1, 31), "failed"), (DAY, "success"),
                             (date(2024, 2, 2), "success")]
    db.execute("SELECT run_date, raw_rows FROM daily_summary ORDER BY 1")
    assert db.fetchall() == [(DAY, 18), (date(2024, 2, 2), 1)]
