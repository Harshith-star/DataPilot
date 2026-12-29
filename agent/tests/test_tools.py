import time

import pytest

import tools


def sql(text):
    return tools.run_sql.invoke({"sql": text})


def test_fixed_tools_describe_the_run(conn):
    assert "raw_rows: 600" in tools.get_run_summary.invoke({})
    assert tools.get_findings.invoke({}) == "row_count_drop on raw_rows: raw_rows is 600"  # no ML
    compared = tools.compare_with_history.invoke({})
    assert "raw_rows: 600.00, usual 1014.50, change -40.9%" in compared  # 20 earlier weekdays
    assert tools.get_schema_changes.invoke({}) == "removed: tips (double)\nadded: tip (double)"
    assert tools.read_logs.invoke({}).startswith("<log_data>\n")


def test_only_this_run_and_earlier_days_are_visible(conn):
    assert sql("SELECT count(*), max(raw_rows), max(run_date) FROM runs").endswith("29 | 1028 | 2024-05-15")
    for table in ("runs", "run_columns", "run_hours", "run_logs", "run_findings"):
        out = sql(f"SELECT * FROM {table}")
        assert "987654" not in out and "made-up" not in out and "2024-05-16 |" not in out


def test_sql_returns_at_most_50_rows(conn):
    out = sql("SELECT generate_series(1, 200) AS n;").splitlines()
    assert out[0] == "n" and out[50] == "50" and len(out) == 52


@pytest.mark.parametrize("text", [
    "DELETE FROM runs", "UPDATE runs SET raw_rows = 1", "DROP VIEW runs", "",
    "SELECT 1; DELETE FROM runs", "SELECT 1) q; DROP VIEW runs; --",
    "WITH x AS (DELETE FROM runs RETURNING *) SELECT * FROM x", "SELECT 1 INTO stolen"])
def test_sql_that_is_not_one_select_is_refused(conn, text):
    assert sql(text).startswith(("Refused", "SQL error"))


@pytest.mark.parametrize("table", ["current_case", "daily_summary", "findings", "agent_cases",
                                   "investigations", "pg_authid"])
def test_reader_cannot_open_the_real_tables(conn, table):
    with conn, conn.cursor() as cur:
        cur.execute("SELECT %s::regclass::oid::regclass::text, current_schema()", (table,))
        schema = cur.fetchone()[1]
    name = table if table == "pg_authid" else f"{schema}.{table}"
    out = sql(f"SELECT * FROM {name}")
    assert "permission denied" in out


def test_reader_cannot_write_even_without_the_checks(conn):
    for text in ("CREATE TABLE stolen (x int)", "DELETE FROM runs"):
        with pytest.raises(tools.psycopg2.Error):
            tools.query(text)


def test_slow_sql_stops_after_5_seconds(conn):
    started = time.monotonic()
    assert "statement timeout" in sql("SELECT pg_sleep(20)")
    assert 4 < time.monotonic() - started < 8
