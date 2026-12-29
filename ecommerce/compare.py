"""Compare the detectors. The only code that reads the labels.

python compare.py tune    choose all settings on January to April 2018 and freeze them
python compare.py test    score May to August 2018, once
"""
import hashlib
import itertools
import json
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.metrics import average_precision_score

import detectors
import features
import load
from faults import FAULTS, LABEL_DIR, SEVERITIES

MAX_FLAGGED = 0.01  # of clean orders
GAP_LIMITS = (0.01, 0.05, 0.5, 1, 2, 5, 10)  # reais
QUANTILES = (0.98, 0.99, 0.995, 0.997, 0.998, 0.999, 0.9995, 0.9999)  # of 2017, for the other rules
OFF = 1e9  # a limit no deviation reaches; JSON has no infinity
METHODS = ("rules", "ml", "rules + ml")


def code_hash():
    names = ("compare.py", "detectors.py", "faults.py", "features.py")
    return hashlib.sha256(b"".join(Path(__file__).with_name(n).read_bytes() for n in names)).hexdigest()[:12]


def read_cases(conn, name):
    """(rule deviations, ML scores, labels), all in case order."""
    scores = features.select(conn, "SELECT case_id, rules, ml FROM anomaly_scores WHERE case_set = %s ORDER BY 1", (name,))
    truth = pd.read_csv(Path(LABEL_DIR, f"labels_{name}.csv"))
    if list(scores["case_id"]) != list(truth["case_id"]):
        sys.exit(f"Scores and labels do not match. Run detectors.py {name} first.")
    return np.array(scores["rules"].tolist()), np.array(scores["ml"].tolist()), truth


def candidate_limits(fit_deviations):
    """Limits to try for each rule, loose to strict, then switched off."""
    out = []
    for k, (name, _) in enumerate(detectors.RULES):
        values = GAP_LIMITS if name == "payment_gap" else np.unique(np.quantile(fit_deviations[:, k], QUANTILES))
        out.append([float(v) for v in values if v > 0] + [OFF])
    return out


def search(deviations, limits, clean, budget, extra=None, starts=3):
    """Limits that catch the most faults while flagging at most `budget` clean cases.

    Changes two rules at a time until nothing improves, from several starting
    points. `extra` marks cases already flagged by the forest. Returns
    (faults caught, -clean flagged, strictness, limits) or None.
    """
    extra = np.zeros(len(clean), dtype=bool) if extra is None else extra
    loosest = np.column_stack([deviations[:, k] > l[0] for k, l in enumerate(limits)]).any(axis=1) | extra
    d, clean, extra = deviations[loosest], clean[loosest], extra[loosest]
    fires = [np.array([d[:, k] > v for v in l]) for k, l in enumerate(limits)]
    n = len(limits)

    def value(choice, flagged):
        alarms = int((flagged & clean).sum())
        if alarms > budget:
            return (-1, -alarms, 0)
        return (int((flagged & ~clean).sum()), -alarms, sum(choice))

    rng, best = np.random.default_rng(0), None
    for start in range(starts):
        choice = [len(l) - 1 if start == 0 else int(rng.integers(len(l))) for l in limits]
        now = value(choice, np.logical_or.reduce([fires[k][choice[k]] for k in range(n)]) | extra)
        improved = True
        while improved:
            improved = False
            for a, b in itertools.combinations(range(n), 2):
                rest = np.logical_or.reduce([fires[k][choice[k]] for k in range(n) if k not in (a, b)]) | extra
                for i, j in itertools.product(range(len(limits[a])), range(len(limits[b]))):
                    trial = [*choice]
                    trial[a], trial[b] = i, j
                    v = value(trial, rest | fires[a][i] | fires[b][j])
                    if v > now:
                        now, choice, improved = v, trial, True
        if now[0] >= 0 and (best is None or now > best[:3]):
            best = (*now, [l[c] for l, c in zip(limits, choice)])
    return best


def ml_threshold(scores, clean, allowed):
    """Lowest threshold that flags at most `allowed` clean cases."""
    return float(np.sort(scores[clean])[::-1][allowed])


def rule_score(deviations, limits):
    """How far the worst rule is over its limit. Above 1 is flagged."""
    return (deviations / np.array(limits)).max(axis=1)


def flags(deviations, ml, settings):
    """{method: flagged}. ml has one column per chosen forest: alone, then combined."""
    alone, combined = settings["ml"], settings["rules + ml"]
    return {"rules": rule_score(deviations, settings["rules"]["limits"]) > 1,
            "ml": ml[:, 0] > alone["threshold"],
            "rules + ml": (rule_score(deviations, combined["limits"]) > 1) | (ml[:, 1] > combined["threshold"])}


def summarise(deviations, ml, truth, settings, days):
    faulty = (truth["fault"] != "clean").to_numpy()
    found = flags(deviations, ml, settings)
    out = {"faults": int(faulty.sum()), "clean": int((~faulty).sum()), "days": days,
           "fault_rate": float(faulty.mean()), "methods": {}}
    for method, flagged in found.items():
        hits, alarms = int((flagged & faulty).sum()), int((flagged & ~faulty).sum())
        out["methods"][method] = {
            "caught": hits, "recall": hits / out["faults"], "clean_flagged": alarms,
            "clean_flagged_share": alarms / out["clean"], "clean_flagged_per_day": alarms / days,
            "precision": hits / (hits + alarms) if hits + alarms else 0.0,
            "by_type": {f: {str(s): int((flagged & (truth["fault"] == f) & (truth["severity"] == s)).sum())
                            for s in SEVERITIES} for f in FAULTS}}
    out["pr_auc"] = {"rules": float(average_precision_score(faulty, rule_score(deviations, settings["rules"]["limits"]))),
                     "ml": float(average_precision_score(faulty, ml[:, 0]))}
    only = {"ml_only": found["ml"] & ~found["rules"] & faulty, "rules_only": found["rules"] & ~found["ml"] & faulty}
    out["overlap"] = {"both": int((found["ml"] & found["rules"] & faulty).sum()),
                      "neither": int((~found["ml"] & ~found["rules"] & faulty).sum()),
                      **{k: truth[v].groupby(["fault", "severity"]).size().rename("n").reset_index().to_dict("records")
                         for k, v in only.items()}}
    return out, found


def days_in(name):
    first, after = (date.fromisoformat(d) for d in features.PERIODS[name])
    return (after - first).days


def tune(conn):
    if Path(LABEL_DIR, "report_test.json").exists():
        sys.exit("The test has already been run, so the settings are frozen.")
    deviations, ml, truth = read_cases(conn, "tuning")
    clean = (truth["fault"] == "clean").to_numpy()
    budget = int(MAX_FLAGGED * clean.sum())
    baseline = features.Baseline(*features.load_period(conn, "fit"))
    fit_rows = baseline.features(*features.load_period(conn, "fit"))
    limits = candidate_limits(detectors.rule_deviations(fit_rows, baseline))
    print(f"{clean.sum():,} clean orders, {(~clean).sum()} faults; at most {budget} clean orders may be flagged")

    rules = search(deviations, limits, clean, budget)
    print(f"rules: {rules[0]} caught, {-rules[1]} clean flagged")
    alone = []
    for i, config in enumerate(detectors.FORESTS):
        threshold = ml_threshold(ml[:, i], clean, budget)
        alone.append((int((ml[~clean, i] > threshold).sum()), -i, threshold))
        print(f"ml {config}: {alone[-1][0]} caught")
    caught, index, threshold = max(alone)
    combined = None
    for i in range(len(detectors.FORESTS)):  # share the same budget between the forest and the rules
        for share in (0.1, 0.2, 0.3, 0.4, 0.5, 0.7, 0.9):
            t = ml_threshold(ml[:, i], clean, int(share * budget))
            found = search(deviations, limits, clean, budget, ml[:, i] > t)
            if found and (combined is None or found[:2] > combined[0][:2]):
                combined = (found, i, t)
    found, i, t = combined
    print(f"rules + ml: {found[0]} caught, {-found[1]} clean flagged ({detectors.FORESTS[i]})")
    settings = {"rules": {"limits": rules[3]}, "ml": {"threshold": threshold},
                "rules + ml": {"limits": found[3], "threshold": t},
                "forests": [detectors.FORESTS[-index], detectors.FORESTS[i]],
                "use_ml": found[0] > rules[0], "code": code_hash()}
    report, _ = summarise(deviations, ml[:, [-index, i]], truth, settings, days_in("tuning"))
    with conn, conn.cursor() as cur:
        cur.execute("DELETE FROM anomaly_settings")
        cur.execute("INSERT INTO anomaly_settings (settings) VALUES (%s)", (json.dumps(settings),))
    Path(LABEL_DIR, "report_tuning.json").write_text(json.dumps({"settings": settings, **report}, indent=1))
    return settings, report


def flagged_clean_orders(conn, deviations, ml, truth, settings, found, count=5):
    """The most extreme clean orders the final detector flagged, one per reason first."""
    method = "rules + ml" if settings["use_ml"] else "rules"
    limits = np.array(settings[method]["limits"])
    over = deviations / limits
    raw = features.Baseline(*features.load_period(conn, "fit")).features(*features.load_cases(conn, "test"))
    rows = []
    for n in np.flatnonzero(found[method] & (truth["fault"] == "clean").to_numpy()):
        k = int(over[n].argmax())
        name, direction = detectors.RULES[k]
        reason = f"{name} {({1: 'high', -1: 'low', 0: 'mismatch'})[direction]}" if over[n, k] > 1 else "isolation forest"
        rows.append({"order_id": truth["order_id"][n], "reason": reason, "score": float(over[n, k]),
                     **{c: None if pd.isna(v) else round(float(v), 3) for c, v in raw.iloc[n].items()}})
    rows.sort(key=lambda r: -r["score"])
    seen, first, rest = set(), [], []
    for r in rows:
        (rest if r["reason"] in seen else first).append(r)
        seen.add(r["reason"])
    reasons = pd.Series([r["reason"] for r in rows]).value_counts().to_dict() if rows else {}
    return (first + rest)[:count], reasons


def test(conn):
    path = Path(LABEL_DIR, "report_test.json")
    if path.exists():
        print("Already tested once. Showing the saved report.")
        return json.loads(path.read_text())
    settings = features.select(conn, "SELECT settings FROM anomaly_settings")["settings"][0]
    if settings["code"] != code_hash():
        sys.exit("The code changed after the settings were frozen. Nothing was run.")
    deviations, ml, truth = read_cases(conn, "test")
    report, found = summarise(deviations, ml, truth, settings, days_in("test"))
    examples, reasons = flagged_clean_orders(conn, deviations, ml, truth, settings, found)
    report = {"settings": settings, **report, "flagged_clean_reasons": reasons, "flagged_clean_examples": examples}
    path.write_text(json.dumps(report, indent=1))
    return report


if __name__ == "__main__":
    if sys.argv[1:] == ["tune"]:
        chosen, result = tune(load.connect())
        print(json.dumps({"settings": chosen, **result}, indent=1))
    elif sys.argv[1:] == ["test"]:
        print(json.dumps(test(load.connect()), indent=1))
    else:
        sys.exit(__doc__)
