"""Write the totals for the dashboard's two E-commerce pages: python export_demo.py

/demo/ecommerce.json holds totals from saved results. It has no labels, order
IDs or Olist rows. Nothing is recalculated and no saved result is changed.
"""
import json
from pathlib import Path

import load
from compare import LABEL_DIR, METHODS
from features import select

OUT = Path("/demo/ecommerce.json")
LIMITATIONS = [
    "The faults are simulated and were designed for this test. Real faults may look different.",
    "Every method missed more than half of the faults. Subtle ones are mostly invisible at a 1% limit.",
    "Freight and weight that do not fit together was a complete failure: each method caught 1 of 80.",
    "Precision depends on the fault rate. If real faults are rarer than in the test, precision will be lower.",
    "The forest flagged slightly more than 1% of clean orders in the test, although it was tuned to 1%.",
    "Only one ML method was tried. Another model, or a rule for the usual freight at a given weight, might do better.",
    "May to August 2018 is now used up, so a new idea needs different test data.",
    "Orders with no items cannot be scored.",
]


def method_totals(report):
    keep = ("caught", "recall", "clean_flagged", "clean_flagged_share", "clean_flagged_per_day", "precision", "by_type")
    return {m: {k: report["methods"][m][k] for k in keep} for m in METHODS}


if __name__ == "__main__":
    conn = load.connect()
    conn.set_session(readonly=True)
    tuning, test = (json.loads(Path(LABEL_DIR, f"report_{name}.json").read_text()) for name in ("tuning", "test"))
    quality = select(conn, "SELECT area, check_name, kind, found, checked FROM quality_results ORDER BY position")
    rows = {t: int(select(conn, f"SELECT count(*) FROM {t}").iloc[0, 0]) for t in (*load.TABLES, "order_summary")}
    only = {k: sum(r["n"] for r in test["overlap"][k]) for k in ("ml_only", "rules_only")}
    OUT.write_text(json.dumps({
        "credit": "Brazilian E-Commerce Public Dataset by Olist, CC BY-NC-SA 4.0",
        "rows": rows, "quality": quality.to_dict("records"),
        "tuning": {"faults": tuning["faults"], "caught": {m: tuning["methods"][m]["caught"] for m in METHODS}},
        "test": {**{k: test[k] for k in ("faults", "clean", "days", "fault_rate", "pr_auc")},
                 "methods": method_totals(test),
                 "overlap": {"both": test["overlap"]["both"], "neither": test["overlap"]["neither"], **only}},
        "limitations": LIMITATIONS}, indent=1) + "\n", encoding="utf-8", newline="\n")
    print(f"{OUT.name}: {OUT.stat().st_size / 1024:.0f} KB")
