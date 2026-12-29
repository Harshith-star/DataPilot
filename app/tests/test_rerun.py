from datetime import date

import pipeline

DAY = date(2024, 1, 10)
TABLES = ("daily_summary", "hourly_aggregates", "schema_snapshot", "run_logs")


def counts(db):
    result = {}
    for table in TABLES:
        db.execute(f"SELECT count(*) FROM {table}")
        result[table] = db.fetchone()[0]
    return result


def test_rerun_replaces_instead_of_duplicating(db):
    pipeline.run(DAY)
    first = counts(db)
    db.execute("SELECT clean_rows FROM daily_summary")
    original = db.fetchone()[0]
    db.execute("UPDATE daily_summary SET clean_rows = -1")  # stale value a re-run must replace

    pipeline.run(DAY)
    second = counts(db)
    print("\nfirst ", first, "\nsecond", second)

    assert first == {"daily_summary": 1, "hourly_aggregates": 24, "schema_snapshot": 19, "run_logs": 1}
    assert second == {**first, "run_logs": 2}  # one log row per attempt
    db.execute("SELECT clean_rows FROM daily_summary")
    assert db.fetchone()[0] == original
