"""Choose the agent's evaluation runs and score its saved diagnoses.

python evaluate_agent.py pick          choose the dev and final runs, once
python evaluate_agent.py dev|final     score saved investigations against the labels

The agent never sees this file or the labels: it runs in another container.
"""
import json
import random
import sys
from datetime import date
from pathlib import Path

import detect
import pipeline
from evaluate import LABEL_DIR, TUNING_SETS, read_labels

SEED = 11
NO_FAULT = "no_fault_or_unclear"
# From 27 January every day has enough history for the rules to judge it.
JUDGED = (date(2024, 1, 27), detect.TUNE_END)
# The baseline: the cause of the first rule in this list that fired. The strict
# rules come first, then the most specific. No LLM and no logs.
RULE_CAUSE = (("schema_change", "renamed_column"), ("duplicates", "duplicates"),
              ("null_pct", "nulls"), ("row_count_drop", "missing_rows"),
              ("value_shift", "wrong_values"))


def baseline(rules):
    return next((cause for rule, cause in RULE_CAUSE if rule in rules), NO_FAULT)


def rule_findings(conn):
    """{(scenario, day): {rule}} for the final detector (version 2 rules, no ML)."""
    with conn, conn.cursor() as cur:
        cur.execute("SELECT scenario_id, run_date, array_agg(DISTINCT rule) FROM findings "
                    "WHERE version = %s AND detector = 'rules' GROUP BY 1, 2", (detect.VERSION,))
        return {(s, d): set(rules) for s, d, rules in cur.fetchall()}


def pick(conn):
    with conn, conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM agent_cases")
        if cur.fetchone()[0]:
            sys.exit("The runs were already chosen.")
    for name in TUNING_SETS:  # version 2 findings were only saved for April so far
        detect.detect(conn, name, JUDGED)
    flagged = sorted(rule_findings(conn))
    rng = random.Random(SEED)

    labels = {k: v for name in TUNING_SETS for k, v in read_labels(name).items()}
    early = [r for r in flagged if r[0] in labels]
    rng.shuffle(early)
    dev = []
    for run in early:  # three different fault types
        if len(dev) < 3 and labels[run[0]]["fault"] not in {labels[s]["fault"] for s, _ in dev}:
            dev.append(run)
    april = [r for r in flagged if r[0] in pipeline.load_manifest("april")]
    normal = [r for r in flagged if r[0] == pipeline.CLEAN and r[1] <= detect.TUNE_END]
    final = april + rng.sample(normal, 3)
    rng.shuffle(final)
    with conn, conn.cursor() as cur:
        for name, runs in (("dev", dev), ("final", final)):
            cur.executemany("INSERT INTO agent_cases VALUES (%s, %s, %s, %s)",
                            [(name, i, *run) for i, run in enumerate(runs, 1)])
    print(f"dev: {len(dev)} runs; final: {len(april)} April runs and 3 of {len(normal)} flagged clean days")


def squash(text):
    return " ".join(text.split())


def quote_found(evidence, outputs):
    """Is the quote really in an output of the tool it names? outputs: [(tool, text)]"""
    return any(tool == evidence["tool"] and squash(evidence["quote"]) in squash(text)
               for tool, text in outputs)


def tally(cases, key):
    return f"{sum(c[key] == c['true'] for c in cases)}/{len(cases)}"


def score(conn, name):
    labels = {k: v["fault"] for s in (*TUNING_SETS, "april") for k, v in read_labels(s).items()}
    rules = rule_findings(conn)
    with conn, conn.cursor() as cur:
        cur.execute("""SELECT DISTINCT ON (c.position) c.scenario_id, c.run_date, i.investigation_id,
                i.status, i.diagnosis, i.seconds, i.cost_usd, i.input_tokens, i.output_tokens, i.code_hash
            FROM agent_cases c LEFT JOIN investigations i ON i.case_set = c.case_set
                AND (i.scenario_id, i.run_date) = (c.scenario_id, c.run_date)
                AND i.status IN ('done', 'invalid')
            WHERE c.case_set = %s ORDER BY c.position, i.investigation_id DESC""", (name,))
        rows = cur.fetchall()
        cur.execute("""SELECT investigation_id, name, output FROM investigation_steps
            WHERE kind = 'tool' ORDER BY investigation_id, step""")
        outputs = {}
        for number, tool, text in cur.fetchall():
            outputs.setdefault(number, []).append((tool, text))
        cur.execute("""SELECT count(*), coalesce(sum(cost_usd), 0) FROM investigations
            WHERE case_set = %s AND status = 'failed'""", (name,))
        failed, failed_cost = cur.fetchone()
    waiting = sum(r[2] is None for r in rows)
    if waiting:
        sys.exit(f"{waiting} of {len(rows)} runs are not investigated yet.")
    cases = []
    for scenario, day, number, status, diagnosis, seconds, cost, tokens_in, tokens_out, code in rows:
        evidence = (diagnosis or {}).get("evidence", [])
        used = outputs.get(number, [])
        cases.append({
            "investigation": number, "scenario": scenario, "day": str(day),
            "true": labels.get(scenario, NO_FAULT), "agent": (diagnosis or {}).get("cause", status),
            "baseline": baseline(rules[scenario, day]), "rules": sorted(rules[scenario, day]),
            "tool_calls": len(used), "evidence": len(evidence),
            "evidence_matched": sum(quote_found(e, used) for e in evidence),
            "seconds": seconds, "cost_usd": cost, "tokens": [tokens_in, tokens_out], "code": code})
    n = len(cases)
    report = {
        "agent": tally(cases, "agent"), "baseline": tally(cases, "baseline"),
        "by_type": {t: {"agent": tally(group, "agent"), "baseline": tally(group, "baseline")}
                    for t in sorted({c["true"] for c in cases})
                    for group in [[c for c in cases if c["true"] == t]]},
        "evidence_matched": f"{sum(c['evidence_matched'] for c in cases)}/{sum(c['evidence'] for c in cases)}",
        "average_seconds": sum(c["seconds"] for c in cases) / n,
        "average_cost_usd": sum(c["cost_usd"] for c in cases) / n,
        "average_tool_calls": sum(c["tool_calls"] for c in cases) / n,
        "interrupted_attempts": failed, "interrupted_cost_usd": failed_cost, "cases": cases}
    Path(LABEL_DIR, f"report_agent_{name}.json").write_text(json.dumps(report, indent=1))
    print(json.dumps({k: v for k, v in report.items() if k != "cases"}, indent=1))
    for c in cases:
        print(f"{c['investigation']:3} {c['scenario']:9} {c['day']} true={c['true']} agent={c['agent']} "
              f"baseline={c['baseline']} rules={','.join(c['rules'])} calls={c['tool_calls']} "
              f"evidence={c['evidence_matched']}/{c['evidence']} {c['seconds']:.1f}s ${c['cost_usd']:.5f}")


if __name__ == "__main__":
    if sys.argv[1:] == ["pick"]:
        pick(pipeline.connect())
    elif sys.argv[1:] in (["dev"], ["final"]):
        score(pipeline.connect(), sys.argv[1])
    else:
        sys.exit(__doc__)
