"""The export must be safe to publish."""
import json
import os
import re
from pathlib import Path

SQL = Path("/demo/demo.sql").read_text()
EVALUATION = Path("/demo/evaluation.json").read_text()
ECOMMERCE = Path("/demo/ecommerce.json").read_text()


def test_no_secrets_or_personal_details():
    for text in (SQL, EVALUATION, ECOMMERCE):
        assert not re.search(r"AIza|api[_-]?key|password|secret|postgres(ql)?://|[\w.]+@[\w.]+\.\w+|C:\\|/Users/", text, re.I)
    assert not any("GEMINI" in name for name in os.environ)


def test_no_labels_for_single_runs():
    assert not re.search(r"\b(april|test|tune)-\d\d\b", EVALUATION)
    assert "cases" not in json.loads(EVALUATION)["agent"]
    assert "severity" not in SQL and "labels" not in SQL


def test_ecommerce_totals_have_no_labels_or_olist_rows():
    assert not re.search(r"[0-9a-f]{32}", ECOMMERCE)  # every Olist ID looks like this
    totals = json.loads(ECOMMERCE)
    assert set(totals) == {"credit", "rows", "quality", "tuning", "test", "limitations"}
    assert set(totals["test"]) == {"faults", "clean", "days", "fault_rate", "pr_auc", "methods", "overlap"}
    for check in totals["quality"]:  # a name and two counts, never a row
        assert set(check) == {"area", "check_name", "kind", "found", "checked"}
        assert isinstance(check["found"], int) and isinstance(check["checked"], int)
    for method in totals["test"]["methods"].values():
        assert all(isinstance(v, (int, float)) for k, v in method.items() if k != "by_type")
        assert all(isinstance(n, int) for counts in method["by_type"].values() for n in counts.values())
    assert set(totals["test"]["overlap"]) == {"both", "neither", "ml_only", "rules_only"}
    assert all(isinstance(n, int) for n in totals["test"]["overlap"].values())
    assert len(ECOMMERCE) < 30_000


def test_export_starts_unreviewed(saved):
    with saved.cursor() as cur:
        cur.execute("SELECT count(*), count(decision), count(decision_note), count(decided_at) FROM investigations")
        assert cur.fetchone() == (23, 0, 0, 0)
