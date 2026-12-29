import json
import random
import re
from datetime import date, datetime, timedelta

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq
import pytest

import detect
import inject
import pipeline

DAY = date(2024, 2, 20)
N = 1000


@pytest.fixture
def table():
    start = datetime(2024, 2, 20, 6)
    pickups = [start + timedelta(seconds=i) for i in range(N)]
    ts, i64, f64 = pa.timestamp("us"), pa.int64(), pa.float64()
    columns = {
        "tpep_pickup_datetime": pa.array(pickups, ts),
        "tpep_dropoff_datetime": pa.array([p + timedelta(minutes=9) for p in pickups], ts),
        "passenger_count": pa.array([1] * N, i64), "trip_distance": pa.array([2.0] * N, f64),
        "RatecodeID": pa.array([1] * N, i64), "store_and_fwd_flag": pa.array(["N"] * N),
        "PULocationID": pa.array([5] * N, i64), "payment_type": pa.array([1] * N, i64),
        "fare_amount": pa.array([10.0] * N, f64), "total_amount": pa.array([15.0] * N, f64),
        "congestion_surcharge": pa.array([2.5] * N, f64), "Airport_fee": pa.array([0.0] * N, f64),
    }
    return pa.table(columns)


@pytest.mark.parametrize("severity", inject.SEVERITIES)
def test_missing_rows(table, severity):
    faulty, _, _ = inject.inject(table, "missing_rows", severity, random.Random(1))
    assert faulty.num_rows == N - round(N * inject.SHARE["missing_rows"][severity - 1])


@pytest.mark.parametrize("severity", inject.SEVERITIES)
def test_duplicates(table, severity):
    faulty, _, _ = inject.inject(table, "duplicates", severity, random.Random(1))
    extra = round(N * inject.SHARE["duplicates"][severity - 1])
    assert faulty.num_rows == N + extra
    assert faulty.to_pandas().duplicated().sum() == extra


@pytest.mark.parametrize("severity", inject.SEVERITIES)
def test_nulls(table, severity):
    faulty, column, _ = inject.inject(table, "nulls", severity, random.Random(1))
    assert faulty[column].null_count == round(N * inject.SHARE["nulls"][severity - 1])
    assert faulty.schema == table.schema
    assert faulty.drop([column]).equals(table.drop([column]))


@pytest.mark.parametrize("severity", inject.SEVERITIES)
def test_wrong_values(table, severity):
    faulty, column, _ = inject.inject(table, "wrong_values", severity, random.Random(1))
    changed = pc.sum(pc.not_equal(faulty[column], table[column])).as_py()
    assert changed == round(N * inject.SHARE["wrong_values"][severity - 1])
    assert faulty.schema == table.schema
    assert faulty.drop([column]).equals(table.drop([column]))


@pytest.mark.parametrize("severity", inject.SEVERITIES)
def test_renamed_column(table, severity):
    faulty, column, _ = inject.inject(table, "renamed_column", severity, random.Random(1))
    changed = [(a, b) for a, b in zip(table.schema.names, faulty.schema.names) if a != b]
    assert len(changed) == 1 and changed[0][0] == column
    assert faulty.rename_columns(table.schema.names).equals(table)


@pytest.mark.parametrize("name", ["tune", "test", "april"])
def test_plan_is_repeatable_balanced_and_inside_its_window(name):
    plan = inject.plan(name)
    assert plan == inject.plan(name)
    assert sorted((f, s) for _, _, f, s in plan) == sorted(
        (f, s) for f in inject.FAULTS for s in inject.SEVERITIES)
    first, last, _ = inject.SETS[name]
    assert all(first <= day <= last for _, day, _, _ in plan)
    assert len({day for _, day, _, _ in plan}) == (14 if name == "tune" else 20)


def test_sets_use_different_seeds():
    assert len({seed for _, _, seed in inject.SETS.values()}) == 3


def test_april_faults_are_all_in_april():
    assert inject.SETS["april"][:2] == detect.APRIL


@pytest.fixture
def small_set(db, conn, table, tmp_path, monkeypatch):
    """The whole tuning set made from small handmade days instead of the real ones."""
    raw, scenarios, labels = (tmp_path / n for n in ("raw", "scenarios", "labels"))
    for folder in (raw, scenarios, labels):
        folder.mkdir()
    pickups = []
    for day in range(16, 30):
        pickups += [datetime(2024, 2, day, 6) + timedelta(seconds=i) for i in range(N)]
    dropoffs = [p + timedelta(minutes=9) for p in pickups]
    big = pa.concat_tables([table] * 14)
    big = inject.replace(big, "tpep_pickup_datetime", pa.array(pickups, pa.timestamp("us")))
    big = inject.replace(big, "tpep_dropoff_datetime", pa.array(dropoffs, pa.timestamp("us")))
    pq.write_table(big, raw / "yellow_tripdata_2024-02.parquet")
    monkeypatch.setattr(pipeline, "RAW_DIR", str(raw))
    monkeypatch.setattr(pipeline, "SCENARIO_DIR", str(scenarios))
    monkeypatch.setattr(inject, "LABEL_DIR", str(labels))
    pipeline.run(DAY)  # clean result; also creates the tables
    raw_bytes = (raw / "yellow_tripdata_2024-02.parquet").read_bytes()
    inject.save_clean_logs(conn)
    inject.make_set("tune", conn)
    assert (raw / "yellow_tripdata_2024-02.parquet").read_bytes() == raw_bytes
    return scenarios, labels


def test_set_is_isolated_and_survives_the_pipeline(db, conn, small_set):
    scenarios, labels_dir = small_set
    labels = json.loads((labels_dir / "labels_tune.json").read_text())

    # Nothing outside the label file names a fault.
    db.execute("SELECT scenario_id, message FROM ingest_logs")
    logs = db.fetchall()
    visible = [m for _, m in logs] + [p.name for p in scenarios.rglob("*")]
    visible.append((scenarios / "tune.json").read_text())
    banned = re.compile(r"missing|renam|duplic|null|wrong|fault|inject|sever|anomal|corrupt", re.I)
    assert [v for v in visible if banned.search(v)] == []
    assert {s for s, _ in logs} == {"clean", *labels}

    # Every scenario runs, including those without a needed column.
    db.execute("SELECT * FROM daily_summary WHERE scenario_id = 'clean'")
    clean = db.fetchall()
    assert pipeline.run_scenarios("tune") == {}
    db.execute("SELECT * FROM daily_summary WHERE scenario_id = 'clean'")
    assert db.fetchall() == clean
    db.execute("SELECT count(*) FROM daily_summary WHERE scenario_id <> 'clean'")
    assert db.fetchone()[0] == 20

    # Each renamed column is reported by the schema rule on real pipeline output.
    runs = detect.load_runs(conn, ["tune"])
    clean = [{**r, "run_date": DAY - timedelta(days=d)} for d in range(-10, 40)
             for r in runs if r["scenario_id"] == "clean"]
    renamed = {s: v["column"] for s, v in labels.items() if v["fault"] == "renamed_column"}
    for run in runs:
        found = {c[1] for c in detect.measure(run, clean) if c[0] == "schema_change"}
        if run["scenario_id"] in renamed:
            assert renamed[run["scenario_id"]] in found and len(found) == 2
        else:
            assert not found


def test_clean_logs_can_hold_harmless_warnings():
    logs = [inject.build_log(DAY, N, N, ["a"], [], random.Random(i)) for i in range(20)]
    warned = [any(level == "WARN" for _, level, _ in log) for log in logs]
    assert any(warned) and not all(warned)
