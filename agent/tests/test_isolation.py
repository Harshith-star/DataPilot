"""The agent's container and views must not give away the answer. Uses the real saved runs."""
import os
import re
from pathlib import Path

import psycopg2
import pytest

import agent
import investigate
import tools

SCENARIO = re.compile(r"\b(april|test|tune)-\d\d\b|scenario|inject|label|\bseed\b", re.I)
ANSWER = re.compile(r"missing|rename|duplicat|\bnulls?\b|wrong|fault|corrupt|incorrect", re.I)


def test_container_has_no_labels_injector_or_evaluation_files():
    names = {p.name for root in ("/agent", "/app", "/data") for p in Path(root).rglob("*")}
    assert "agent.py" in names
    assert not [n for n in names if re.search(r"label|inject|evaluat|report_|\.parquet$", n)]
    mounts = [line.split()[3:5] for line in Path("/proc/self/mountinfo").read_text().splitlines()]
    assert any(target == "/agent" for _, target in mounts)
    assert not [m for m in mounts for path in m if re.search(r"/(data|evaluation|scenarios|raw|app)$", path)]


def test_prompt_and_tool_descriptions_name_no_scenario():
    text = agent.PROMPT + agent.REPORT + "".join(t.description for t in agent.TOOLS)
    assert not SCENARIO.search(text)


@pytest.fixture
def real_cases():
    """Every chosen run. The case shown before the test is put back afterwards."""
    conn = psycopg2.connect("")
    cur = conn.cursor()
    cur.execute("SELECT scenario_id, run_date FROM agent_cases")
    cases = cur.fetchall()
    assert len(cases) == 22
    investigate.setup(conn)
    cur.execute("SELECT scenario_id, run_date FROM current_case")
    before = cur.fetchone()
    yield conn, cases
    if before:
        investigate.set_case(conn, *before)
    conn.close()


def test_no_tool_output_names_a_scenario_and_no_log_names_the_fault(real_cases):
    conn, cases = real_cases
    for scenario, day in cases:
        investigate.set_case(conn, scenario, day)
        outputs = {t.name: t.invoke({}) for t in tools.TOOLS if t.name != "run_sql"}
        for table in ("runs", "run_columns", "run_logs", "run_hours", "run_findings"):
            outputs[table] = tools.run_sql.invoke({"sql": f"SELECT * FROM {table}"})
            assert not outputs[table].startswith("SQL error")
        leaks = [name for name, text in outputs.items() if SCENARIO.search(text) or scenario in text.split()]
        assert not leaks
        assert not ANSWER.search(outputs["read_logs"])
        assert tools.run_sql.invoke({"sql": f"SELECT max(run_date) = '{day}' AS ok FROM runs"}) == "ok\nTrue"
