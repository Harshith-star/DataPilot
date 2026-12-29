"""Write the small demo export from saved results: python export_demo.py

/demo/demo.sql          runs, findings, investigations and their steps
/demo/evaluation.json   evaluation totals, also shown by the real dashboard

It reads the database and the saved reports and changes neither. Per-run labels
are left out. Review decisions are left out too, so the demo starts unreviewed.
"""
import json
from datetime import date
from pathlib import Path

import psycopg2

import detect
import evaluate

OUT = Path("/demo")
TABLES = {  # table: (columns to leave empty, filter)
    "daily_summary": ((), "true"),
    "findings": ((), "version = 2 AND detector = 'rules'"),
    "investigations": (("decision", "decision_note", "decided_at"), "true"),
    "investigation_steps": ((), "true"),
}
LIMITATIONS = [
    "All faults are simulated copies of real days, and the delivery logs are simulated too.",
    "Every simulated fault except a renamed column leaves a clear log line. Real logs may not, so the "
    "agent's score is probably flattering. The baseline does not read logs.",
    "The test sets are small: 20 detector faults (4 per type), and 19 agent runs scored once. The agent's "
    "answers can vary between runs.",
    "The final detector still misses row losses of up to 35% and small distance errors.",
    "The agent was only tested on faults the detector caught, so missed faults never reach it.",
    "The agent's one wrong answer called a quiet clean day missing rows.",
    "The baseline checks nulls before row drops. The opposite order would have scored 15 of 19.",
    "A matching quote shows the evidence is real, not that the reasoning is right.",
]


def write_sql(conn):
    lines = ["-- Saved DataPilot results for the demo. Made by app/export_demo.py; do not edit.", "BEGIN;"]
    with conn.cursor() as cur:
        for table, (empty, condition) in TABLES.items():
            cur.execute(f"SELECT * FROM {table} WHERE {condition} ORDER BY 1, 2, 3")
            names = [d.name for d in cur.description]
            for row in cur.fetchall():
                values = dict(zip(names, row))
                for name in empty:
                    values[name] = None
                if values.get("error"):  # keep the kind of error, not the provider's account message
                    values["error"] = values["error"].split(":")[0]
                values = [json.dumps(v) if isinstance(v, dict) else v for v in values.values()]
                marks = ", ".join(["%s"] * len(values))
                lines.append(cur.mogrify(f"INSERT INTO {table} ({', '.join(names)}) OVERRIDING SYSTEM VALUE "
                                         f"VALUES ({marks});", values).decode())
    (OUT / "demo.sql").write_text("\n".join([*lines, "COMMIT;", ""]), encoding="utf-8", newline="\n")


def detector_rows(conn):
    march = evaluate.report(conn, "test", 1, date(2024, 3, 1), detect.TUNE_END)
    saved = json.loads(Path(evaluate.LABEL_DIR, "v1/report_test.json").read_text())
    april = json.loads(Path(evaluate.LABEL_DIR, "report_april_v2.json").read_text())
    names = {"rules": "rules only", "ML": "ML only", "rules + ML": "rules + ML"}
    keep = ("precision", "recall", "f1", "false_alarms", "new_finding_recall", "recall_by_fault")
    rows = []
    for version, month, report in ((1, "March 2024", march), (2, "April 2024", april)):
        for method, scores in report["methods"].items():
            if version == 1:  # new-finding recall was added later; the rest must equal the saved report
                old = saved["methods"][names[method]]
                assert all(scores[k] == old[k] for k in keep if k in old), method
            rows.append({"version": version, "month": month, "method": method,
                         "clean_days": report["clean_runs"], **{k: scores[k] for k in keep}})
    return rows


if __name__ == "__main__":
    conn = psycopg2.connect("")
    conn.set_session(readonly=True)
    write_sql(conn)
    agent = json.loads(Path(evaluate.LABEL_DIR, "report_agent_final.json").read_text())
    del agent["cases"]  # per-run labels
    (OUT / "evaluation.json").write_text(json.dumps(
        {"detector": detector_rows(conn), "agent": agent, "limitations": LIMITATIONS}, indent=1) + "\n",
        encoding="utf-8", newline="\n")
    for path in sorted(OUT.iterdir()):
        print(f"{path.name}: {path.stat().st_size / 1024:.0f} KB")
