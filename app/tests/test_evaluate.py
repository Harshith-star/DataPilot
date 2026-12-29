"""Label isolation, and the scoring arithmetic on hand-worked numbers."""
from datetime import date
from pathlib import Path

import pytest

import detect
import evaluate

APP = Path(__file__).parents[1]
D1, D2, D3 = (date(2024, 3, d) for d in (1, 2, 3))


def test_only_the_injector_and_evaluator_mention_labels():
    users = {p.name for p in APP.glob("*.py")
             if any(w in p.read_text().lower() for w in ("/data/evaluation", "label_dir", "labels_"))}
    assert users == {"inject.py", "evaluate.py", "evaluate_agent.py", "export_demo.py"}
    for name in ("pipeline.py", "detect.py"):
        code = (APP / name).read_text()
        assert "import inject" not in code and "import evaluate" not in code


def test_injector_only_writes_labels():
    lines = [l for l in (APP / "inject.py").read_text().splitlines() if "LABEL_DIR" in l]
    assert len(lines) == 3  # docstring, constant, write
    assert "write_text" in lines[-1]


def test_normal_container_cannot_see_labels():
    assert not Path("/data/evaluation").exists()


def test_metrics_by_hand():
    faulty, clean = {1, 2, 3, 4}, {5, 6, 7}
    assert evaluate.metrics({1, 2, 3, 5}, faulty, clean) == pytest.approx(
        {"precision": 0.75, "recall": 0.75, "f1": 0.75, "false_alarms": 1})
    assert evaluate.metrics(set(), faulty, clean)["f1"] == 0


def test_relevant_findings():
    nulls = {"fault": "nulls", "severity": 1, "column": "fare_amount"}
    assert evaluate.is_relevant(nulls, "null_pct", "fare_amount")
    assert not evaluate.is_relevant(nulls, "null_pct", "Airport_fee")
    assert not evaluate.is_relevant(nulls, "row_count_drop", "raw_rows")
    wrong = {"fault": "wrong_values", "severity": 1, "column": "trip_distance"}
    assert evaluate.is_relevant(wrong, "value_shift", "raw_median_distance")
    assert not evaluate.is_relevant(wrong, "value_shift", "raw_mean_fare")


def test_new_finding_recall_ignores_what_the_clean_day_already_showed():
    labels = {s: {"fault": "wrong_values", "severity": 1, "column": "fare_amount"} for s in "abc"}
    shift = ("rules", "value_shift", "raw_mean_fare")
    findings = {("a", D1): {shift}, ("clean", D1): {shift},  # flagged anyway
                ("b", D2): {shift},                          # new
                ("c", D3): {("rules", "null_pct", "fare_amount")}}  # new but not relevant
    r = evaluate.score({"a": D1, "b": D2, "c": D3}, [D1, D2, D3], findings, labels)["rules"]
    assert (r["recall"], r["new_finding_recall"], r["false_alarms"]) == (1, pytest.approx(1 / 3), 1)


def test_best_stays_within_the_allowance_and_breaks_ties_strictly():
    loose = {"spreads": 2, "null_rise": 1, "minimum": {"x": 5}}
    strict = {"spreads": 3, "null_rise": 1, "minimum": {"x": 5}}
    results = [(9, 40, 40, loose), (3, 30, 30, loose), (3, 30, 30, strict), (4, 30, 35, loose)]
    assert evaluate.best(results, 5) == (3, 30, 30, strict)


def test_tuning_data_ends_before_april():
    assert detect.TUNE_END < detect.APRIL[0]


def test_loading_for_tuning_never_returns_april(db, conn):
    import pipeline
    pipeline.connect().close()  # create the tables
    for day in ("2024-03-31", "2024-04-01"):
        db.execute("INSERT INTO daily_summary (run_date, raw_rows, raw_duplicates, clean_rows, "
                   "load_seconds) VALUES (%s, 1, 0, 1, 0)", (day,))
        db.execute("INSERT INTO schema_snapshot (run_date, position, column_name, data_type) "
                   "VALUES (%s, 1, 'a', 'int')", (day,))
    assert [r["run_date"] for r in detect.load_runs(conn)] == [date(2024, 3, 31)]
