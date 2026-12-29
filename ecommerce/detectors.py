"""Score every case with the rules and the Isolation Forest: python detectors.py tuning|test

This file never sees which cases are faulty. Limits are chosen by compare.py.
"""
import sys

import numpy as np
from psycopg2.extras import execute_values
from sklearn.ensemble import IsolationForest

import features
import load

# (feature, direction). A rule fires when its deviation is above its limit.
# payment_gap is in reais either way; the rest are robust spreads from the 2017 median.
RULES = [("payment_gap", 0), ("total_price", 1), ("total_freight", 1), ("weight_g", 1), ("weight_g", -1),
         ("freight_ratio", 1), ("freight_ratio", -1), ("freight_per_kg", 1), ("freight_per_kg", -1),
         ("price_vs_category", 1), ("price_vs_category", -1), ("item_count", 1), ("installments", 1)]
# From the usual 256 orders per tree up to nearly all of 2017.
FORESTS = [{"max_samples": s, "max_features": f} for s in (256, 2048, 16384, 44000) for f in (0.5, 1.0)]
TREES, SEED = 300, 0


def rule_deviations(raw, baseline):
    """One column per rule. A missing value never fires a rule."""
    scaled = baseline.scale(raw)
    columns = [raw[name].abs() if name == "payment_gap" else direction * scaled[name] for name, direction in RULES]
    return np.nan_to_num(np.column_stack(columns), nan=0.0).clip(min=0)


def forest_input(raw, baseline):
    """A missing value is placed at the 2017 median."""
    return baseline.scale(raw).fillna(0.0).to_numpy()


def fit_forest(rows, config):
    size = min(config["max_samples"], len(rows))
    return IsolationForest(n_estimators=TREES, random_state=SEED, n_jobs=4, max_samples=size,
                           max_features=config["max_features"]).fit(rows)


def fit(conn):
    """(baseline, scaled 2017 rows). Only the fit period is read."""
    orders, items = features.load_period(conn, "fit")
    baseline = features.Baseline(orders, items)
    return baseline, forest_input(baseline.features(orders, items), baseline)


def score(conn, case_set, configs):
    baseline, rows = fit(conn)
    raw = baseline.features(*features.load_cases(conn, case_set))
    rules, scaled = rule_deviations(raw, baseline), forest_input(raw, baseline)
    ml = np.column_stack([-fit_forest(rows, c).score_samples(scaled) for c in configs])
    with conn, conn.cursor() as cur:
        cur.execute("DELETE FROM anomaly_scores WHERE case_set = %s", (case_set,))
        execute_values(cur, "INSERT INTO anomaly_scores VALUES %s",
                       [(case_set, int(i), r.tolist(), m.tolist()) for i, r, m in zip(raw.index, rules, ml)])
    print(f"{case_set}: {len(raw):,} cases scored")


if __name__ == "__main__":
    conn = load.connect()
    if sys.argv[1:] == ["tuning"]:
        score(conn, "tuning", FORESTS)
    elif sys.argv[1:] == ["test"]:
        saved = features.select(conn, "SELECT settings FROM anomaly_settings")
        if saved.empty:
            sys.exit("No frozen settings yet. Run compare.py tune first.")
        score(conn, "test", saved["settings"][0]["forests"])  # only the chosen forests
    else:
        sys.exit(__doc__)
