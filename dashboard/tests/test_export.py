"""The export must be safe to publish."""
import json
import os
import re
from pathlib import Path

SQL = Path("/demo/demo.sql").read_text()
EVALUATION = Path("/demo/evaluation.json").read_text()


def test_no_secrets_or_personal_details():
    for text in (SQL, EVALUATION):
        assert not re.search(r"AIza|api[_-]?key|password|secret|postgres(ql)?://|[\w.]+@[\w.]+\.\w+|C:\\|/Users/", text, re.I)
    assert not any("GEMINI" in name for name in os.environ)


def test_no_labels_for_single_runs():
    assert not re.search(r"\b(april|test|tune)-\d\d\b", EVALUATION)
    assert "cases" not in json.loads(EVALUATION)["agent"]
    assert "severity" not in SQL and "labels" not in SQL


def test_export_starts_unreviewed(saved):
    with saved.cursor() as cur:
        cur.execute("SELECT count(*), count(decision), count(decision_note), count(decided_at) FROM investigations")
        assert cur.fetchone() == (23, 0, 0, 0)
