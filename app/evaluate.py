"""The only code that reads the true labels.

python evaluate.py tune     choose the settings on January to March and freeze them
python evaluate.py april    score the saved April findings, once
"""
import itertools
import json
import sys
from pathlib import Path

import numpy as np

import detect
import pipeline

LABEL_DIR = "/data/evaluation"
TUNING_SETS = ("tune", "test")  # the February and March faults from version 1
METHODS = {"rules": {"rules"}, "ML": {"ml"}, "rules + ML": {"rules", "ml"}}
TARGET, MOST = 0.10, 0.15  # share of clean days that may be flagged

# Values tried when tuning. A minimum is the smallest change that matters.
MINIMUMS = {
    "raw_rows": (10, 15, 20),
    "null_pct": (1,),
    "raw_invalid_pct": (1, 1.5, 2, 3),
    "raw_mean_fare": (5, 8, 10, 12),
    "raw_median_fare": (6, 8, 12),  # one $0.70 fare step is about 5.5%
    "raw_mean_distance": (30, 50, 75, 100),
    "raw_median_distance": (5, 6, 8, 10),
}
NULL_RISES = (0.5, 0.75, 1.0, 1.5)
SPREADS = (2, 2.5, 3)

RELEVANT_RULE = {"missing_rows": "row_count_drop", "renamed_column": "schema_change",
                 "duplicates": "duplicates", "nulls": "null_pct", "wrong_values": "value_shift"}
VALUE_METRICS = {"fare_amount": ("raw_mean_fare", "raw_median_fare"),
                 "trip_distance": ("raw_mean_distance", "raw_median_distance")}


def read_labels(name):
    return json.loads(Path(LABEL_DIR, f"labels_{name}.json").read_text())


def is_relevant(label, rule, subject):
    """Does this finding point at the fault that was injected?"""
    if rule == "isolation_forest":
        return True  # it gives no reason, so any new flag counts
    if rule != RELEVANT_RULE[label["fault"]]:
        return False
    column = label["column"]
    return column is None or subject in (column, *VALUE_METRICS.get(column, ()))


def metrics(flagged, faulty, clean):
    """Precision, recall, F1 and false alarms. All arguments are sets of runs."""
    hits, alarms = len(flagged & faulty), len(flagged & clean)
    precision = hits / (hits + alarms) if hits + alarms else 0.0
    recall = hits / len(faulty)
    f1 = 2 * precision * recall / (precision + recall) if hits else 0.0
    return {"precision": precision, "recall": recall, "f1": f1, "false_alarms": alarms}


def score(faults, clean, findings, labels):
    """Score every method.

    faults: {scenario: day}, clean: days, findings: {(scenario, day): {(detector, rule, subject)}}
    """
    faulty, clean_runs = set(faults.items()), {(pipeline.CLEAN, d) for d in clean}
    result = {}
    for method, detectors in METHODS.items():
        found = {run: {f[1:] for f in fs if f[0] in detectors} for run, fs in findings.items()}
        flagged = {run for run, fs in found.items() if fs}
        new = {(s, d) for s, d in faulty
               if any(is_relevant(labels[s], *f)
                      for f in found.get((s, d), set()) - found.get((pipeline.CLEAN, d), set()))}
        def by(group, hits):
            values = sorted({labels[s][group] for s in faults})
            return {str(v): f"{sum(labels[s][group] == v for s, _ in hits)}/"
                            f"{sum(labels[s][group] == v for s in faults)}" for v in values}
        def names(runs):
            return [{"scenario": s, "day": str(d), **labels[s]} for s, d in sorted(runs)]
        result[method] = {
            **metrics(flagged, faulty, clean_runs), "new_finding_recall": len(new) / len(faulty),
            "recall_by_fault": by("fault", flagged & faulty),
            "recall_by_severity": by("severity", flagged & faulty),
            "new_finding_by_fault": by("fault", new), "new_finding_by_severity": by("severity", new),
            "missed": names(faulty - flagged),
            "caught_without_a_relevant_new_finding": names((faulty & flagged) - new)}
    return result


def rule_findings(measured, settings):
    return {run: {("rules", m[0], m[1]) for m in ms if detect.is_finding(m, settings)}
            for run, ms in measured.items()}


def search_rules(measured, faults, clean, labels):
    """[(alarms, new findings, recall hits, settings)] for every combination tried.

    Each metric's findings are worked out once per value, then combined.
    """
    order = sorted(measured)
    position = {run: i for i, run in enumerate(order)}
    is_clean = np.array([s == pipeline.CLEAN and d in clean for s, d in order])
    is_fault = np.array([s in faults for s, _ in order])
    results = []
    for spreads in SPREADS:
        choices = []
        for name, values in {"strict": (0,), **MINIMUMS}.items():
            options = []
            rises = NULL_RISES if name == "null_pct" else (0,)
            for value, rise in itertools.product(values, rises):
                trial = {"spreads": spreads, "null_rise": rise, "minimum": {name: value}}
                found = {}
                for run, ms in measured.items():
                    mine = [m for m in ms if name == ("strict" if np.isinf(m[2]) else
                            "null_pct" if m[0] == "null_pct" else m[1])]
                    found[run] = {(m[0], m[1]) for m in mine if detect.is_finding(m, trial)}
                flags, new = np.zeros((2, len(order)), dtype=bool)
                for run, fs in found.items():
                    flags[position[run]] = bool(fs)
                    if run[0] in faults:
                        twin = found[(pipeline.CLEAN, run[1])]
                        new[position[run]] = any(is_relevant(labels[run[0]], *f) for f in fs - twin)
                options.append((name, value, rise, flags, new))
            choices.append(options)
        for combo in itertools.product(*choices):
            flags = np.logical_or.reduce([c[3] for c in combo])
            new = np.logical_or.reduce([c[4] for c in combo])
            settings = {"spreads": spreads,
                        "null_rise": next(c[2] for c in combo if c[0] == "null_pct"),
                        "minimum": {c[0]: c[1] for c in combo if c[0] != "strict"}}
            results.append((int((flags & is_clean).sum()), int(new.sum()),
                            int((flags & is_fault).sum()), settings))
    return results


def best(results, allowed):
    """Most relevant new findings within the allowance; then fewest alarms; then the
    strictest settings, so ties do not pick a needlessly sensitive one."""
    return max((r for r in results if r[0] <= allowed),
               key=lambda r: (r[1], -r[0], r[2], r[3]["spreads"], r[3]["null_rise"],
                              sum(r[3]["minimum"].values())))


def held_out_scores(runs, clean, judged):
    """ML scores where the model never saw the day being scored (5 folds)."""
    scores = {}
    for fold in range(5):
        days = set(judged[fold::5])
        forest = detect.Forest(clean, skip=days)
        for run in runs:
            if run["run_date"] in days:
                scores[run["scenario_id"], run["run_date"]] = forest.score(run)
    return scores


def tune(conn):
    if Path(LABEL_DIR, "report_april_v2.json").exists():
        sys.exit("April has already been evaluated, so the settings are frozen.")
    labels = {k: v for name in TUNING_SETS for k, v in read_labels(name).items()}
    faults = {k: v for name in TUNING_SETS for k, v in pipeline.load_manifest(name).items()}
    runs = detect.load_runs(conn, TUNING_SETS)
    clean = detect.clean_days(runs)
    measured = {(r["scenario_id"], r["run_date"]): detect.measure(r, clean) for r in runs}
    measured = {run: ms for run, ms in measured.items() if ms is not None}
    judged = sorted(d for s, d in measured if s == pipeline.CLEAN)
    print(f"{len(clean)} clean days, {len(judged)} with enough history; {len(faults)} faults")

    results = search_rules(measured, faults, set(judged), labels)
    print(f"\nRules: best of {len(results)} combinations at each allowance")
    for share in (0.03, 0.05, 0.10, 0.15, 0.20, 0.30):
        if min(r[0] for r in results) > share * len(judged):
            print(f"  up to {share:4.0%} of clean days: not possible with these values")
            continue
        alarms, new, hits, _ = best(results, share * len(judged))
        print(f"  up to {share:4.0%} of clean days: {alarms:2} flagged, recall {hits}/{len(faults)}, "
              f"new-finding recall {new}/{len(faults)}")
    at_target, at_most = (best(results, share * len(judged)) for share in (TARGET, MOST))
    chosen = at_most if at_most[1] > at_target[1] else at_target
    settings = chosen[3]

    scores = held_out_scores(runs, clean, judged)
    by_rules = rule_findings(measured, settings)

    def with_ml(threshold):
        return {run: by_rules[run] | ({("ml", "isolation_forest", "all_metrics")}
                                      if scores[run] > threshold else set()) for run in measured}

    print("\nML added to the chosen rules (scores from models that never saw the day)")
    options = []
    for threshold in sorted(scores[pipeline.CLEAN, d] for d in judged):
        options.append((threshold, score(faults, judged, with_ml(threshold), labels)))
    for share in (0.05, 0.10, 0.15, 0.20, 0.30):
        for method in ("ML", "rules + ML"):
            fit = [o for o in options if o[1][method]["false_alarms"] <= share * len(judged)]
            if fit:
                r = fit[0][1][method]
                print(f"  {method:10} up to {share:4.0%}: {r['false_alarms']:2} flagged, recall "
                      f"{r['recall']:.3f}, new-finding recall {r['new_finding_recall']:.3f}")
    # Lowest threshold that keeps rules + ML within the most we allow.
    threshold, tuned = next(o for o in options
                            if o[1]["rules + ML"]["false_alarms"] <= MOST * len(judged))
    settings["ml_threshold"] = threshold
    settings["use_ml"] = round(tuned["rules + ML"]["new_finding_recall"] * len(faults)) > at_most[1]
    with conn, conn.cursor() as cur:
        cur.execute("INSERT INTO detector_settings VALUES (%s, %s) ON CONFLICT (version) "
                    "DO UPDATE SET settings = excluded.settings", (detect.VERSION, json.dumps(settings)))
    Path(LABEL_DIR, "report_tune_v2.json").write_text(
        json.dumps({"settings": settings, "methods": tuned,
                    "clean_flags": {str(d): sorted(map(str, with_ml(threshold)[pipeline.CLEAN, d]))
                                    for d in judged if with_ml(threshold)[pipeline.CLEAN, d]}}, indent=1))
    print("\nfrozen settings:", json.dumps(settings))
    for method, r in tuned.items():
        print(f"  {method:10} " + ", ".join(f"{k} {r[k]:.3g}" for k in (
            "precision", "recall", "f1", "false_alarms", "new_finding_recall")), r["new_finding_by_fault"])


def report(conn, name, version, first, last):
    """Score saved findings of one detector version on one set."""
    faults = pipeline.load_manifest(name)
    with conn, conn.cursor() as cur:
        cur.execute("SELECT run_date FROM daily_summary WHERE scenario_id = 'clean' "
                    "AND run_date BETWEEN %s AND %s ORDER BY 1", (first, last))
        clean = [d for d, in cur.fetchall()]
        cur.execute("SELECT scenario_id, run_date, detector, rule, subject, message FROM findings "
                    "WHERE version = %s AND run_date BETWEEN %s AND %s ORDER BY 2, 3, 4, 5",
                    (version, first, last))
        rows = [r for r in cur.fetchall() if r[0] == pipeline.CLEAN or r[0] in faults]
    findings, flags = {}, {}
    for scenario, day, detector, rule, subject, message in rows:
        findings.setdefault((scenario, day), set()).add((detector, rule, subject))
        if scenario == pipeline.CLEAN:
            flags.setdefault(str(day), []).append(f"{detector}/{rule}: {message}")
    return {"faulty_runs": len(faults), "clean_runs": len(clean),
            "methods": score(faults, clean, findings, read_labels(name)), "clean_flags": flags}


if __name__ == "__main__":
    if sys.argv[1:] == ["tune"]:
        tune(pipeline.connect())
    elif sys.argv[1:] == ["april"]:
        saved = Path(LABEL_DIR, "report_april_v2.json")
        if saved.exists():
            print("Already evaluated once. Showing the saved report.")
        else:
            saved.write_text(json.dumps(report(pipeline.connect(), "april", detect.VERSION,
                                               *detect.APRIL), indent=1))
        print(saved.read_text())
    else:
        sys.exit(__doc__)
