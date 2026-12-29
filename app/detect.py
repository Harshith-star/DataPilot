"""Flag unusual runs by comparing each day with earlier days: python detect.py april

A day is compared with the clean days of the same type (weekday or weekend) in
the WINDOW_DAYS before it, using the median and MAD. Later days are never used.
The settings are chosen by evaluate.py on January to March. This file never
sees the true labels.
"""
import math
import sys
from datetime import date, timedelta

import numpy as np
from psycopg2.extras import RealDictCursor, execute_values
from sklearn.ensemble import IsolationForest

import pipeline

VERSION = 2  # version 1 (fixed limits, scored on March) stays in the findings table
TUNE_END = date(2024, 3, 31)  # tuning and model fitting stop here
APRIL = (date(2024, 4, 1), date(2024, 4, 30))

WINDOW_DAYS = 28  # about 20 weekdays or 8 weekend days
MIN_HISTORY = 6   # earlier days of the same type needed before a day is judged
MAX_DUPLICATE_PCT = 0.15  # fixed: exact copies are never normal
RELATIVE = ("raw_rows", "raw_mean_fare", "raw_median_fare", "raw_mean_distance",
            "raw_median_distance")
SHIFTS = RELATIVE[1:]


def load_runs(conn, sets=(), end=TUNE_END):
    """Clean days up to `end`, plus the scenarios of the named sets, as dicts."""
    scenarios = [pipeline.CLEAN, *(s for name in sets for s in pipeline.load_manifest(name))]
    with conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute("SELECT * FROM daily_summary WHERE scenario_id = ANY(%s) AND run_date <= %s "
                    "ORDER BY scenario_id, run_date", (scenarios, end))
        runs = [dict(r) for r in cur.fetchall()]
        cur.execute("SELECT * FROM schema_snapshot WHERE scenario_id = ANY(%s) AND run_date <= %s",
                    (scenarios, end))
        columns = {}
        for c in cur.fetchall():
            columns.setdefault((c["scenario_id"], c["run_date"]), []).append(c)
    for run in runs:
        found = columns[run["scenario_id"], run["run_date"]]
        run["types"] = {c["column_name"]: c["data_type"] for c in found}
        run["nulls"] = {c["column_name"]: c["raw_null_pct"] for c in found}
        rows = run["raw_rows"]
        run["duplicate_pct"] = 100 * run["raw_duplicates"] / rows if rows else None
    return runs


def clean_days(runs):
    return [r for r in runs if r["scenario_id"] == pipeline.CLEAN]


def history(run, clean):
    """Earlier clean days of the same type within the window, oldest first."""
    day = run["run_date"]
    return sorted((r for r in clean
                   if day - timedelta(days=WINDOW_DAYS) <= r["run_date"] < day
                   and (r["run_date"].weekday() >= 5) == (day.weekday() >= 5)),
                  key=lambda r: r["run_date"])


def compare(value, earlier, relative):
    """(usual value, change, spread of earlier changes); % of usual if relative."""
    earlier = np.array(earlier, dtype=float)
    usual = float(np.median(earlier))
    scale = 100 / usual if relative else 1.0
    spread = 1.4826 * float(np.median(np.abs(earlier - usual))) * scale
    return usual, (value - usual) * scale, spread


def measure(run, clean):
    """Compare a run with its earlier days. None means there is too little history.

    Returns [(rule, subject, change, spread, usual, message)]. Schema changes and
    duplicates get an infinite change, so no setting can hide them.
    """
    past = history(run, clean)
    if len(past) < MIN_HISTORY:
        return None
    out = []

    def strict(rule, subject, message):
        out.append((rule, subject, math.inf, 0.0, 0.0, message))

    def rolling(rule, subject, value, earlier, relative, direction):
        """direction: +1 rises only, -1 drops only, 0 both."""
        if value is None:  # column or rows absent: other rules report that
            return
        usual, change, spread = compare(value, earlier, relative)
        change = change * direction if direction else abs(change)
        out.append((rule, subject, change, spread, usual,
                    f"{subject} is {value:.2f}, usually {usual:.2f} over {len(past)} earlier days"))

    expected, types = past[-1]["types"], run["types"]
    for c in sorted(expected.keys() | types.keys()):
        if expected.get(c) != types.get(c):
            strict("schema_change", c,
                   f"{c} is {types.get(c, 'absent')}, usually {expected.get(c, 'absent')}")
    if (run["duplicate_pct"] or 0) > MAX_DUPLICATE_PCT:
        strict("duplicates", "duplicate_pct", f"{run['duplicate_pct']:.2f}% of rows are exact copies")
    for c, value in run["nulls"].items():
        known = [r["nulls"][c] for r in past if c in r["nulls"]]
        if len(known) >= MIN_HISTORY:
            rolling("null_pct", c, value, known, False, 1)
    for metric, rule, direction in [("raw_rows", "row_count_drop", -1),
                                    ("raw_invalid_pct", "invalid_pct", 1),
                                    *((m, "value_shift", 0) for m in SHIFTS)]:
        rolling(rule, metric, run[metric], [r[metric] for r in past], metric in RELATIVE, direction)
    return out


def is_finding(measurement, settings):
    """Big enough to matter AND unusual for this metric.

    settings["minimum"] holds the smallest change that matters: % of usual for
    RELATIVE metrics, percentage points for the rest. A column's nulls must also
    rise by settings["null_rise"] times their usual level.
    """
    rule, subject, change, spread, usual, _ = measurement
    if math.isinf(change):
        return True
    minimum = settings["minimum"]["null_pct" if rule == "null_pct" else subject]
    if rule == "null_pct":
        minimum = max(minimum, settings["null_rise"] * usual)
    return change >= minimum and change > settings["spreads"] * spread


def features(run, clean):
    """Deviations from the rolling baseline, for the Isolation Forest."""
    past = history(run, clean)
    row = []
    for metric in (*RELATIVE, "raw_invalid_pct", "raw_null_pct"):
        if run[metric] is None:  # could not be measured
            row.append(0.0)
            continue
        _, change, spread = compare(run[metric], [r[metric] for r in past], metric in RELATIVE)
        # The floor stops a very steady metric turning tiny changes into huge ones.
        row.append(float(np.clip(change / max(spread, 2.0 if metric in RELATIVE else 0.5), -10, 10)))
    return [*row, min(run["duplicate_pct"] or 0, 10)]


class Forest:
    """Isolation Forest fitted on clean days up to TUNE_END that have enough history."""

    def __init__(self, clean, skip=()):
        self.clean = clean
        rows = [features(r, clean) for r in clean
                if r["run_date"] <= TUNE_END and r["run_date"] not in skip
                and len(history(r, clean)) >= MIN_HISTORY]
        self.model = IsolationForest(n_estimators=300, random_state=0).fit(rows)

    def score(self, run):
        """Higher is more unusual."""
        return float(-self.model.score_samples([features(run, self.clean)])[0])


def detect(conn, name, window):
    """Save version 2 findings for a scenario set and the clean days in its window."""
    with conn, conn.cursor() as cur:
        cur.execute("SELECT settings FROM detector_settings WHERE version = %s", (VERSION,))
        row = cur.fetchone()
    if row is None:
        sys.exit("No settings yet. Run evaluate.py tune first.")
    settings = row[0]
    runs = load_runs(conn, [name], window[1])
    clean = clean_days(runs)
    forest = Forest(clean)
    judged = [r for r in runs if r["scenario_id"] != pipeline.CLEAN or r["run_date"] >= window[0]]
    with conn, conn.cursor() as cur:
        for run in judged:
            found = [("rules", m[0], m[1], m[5]) for m in measure(run, clean) if is_finding(m, settings)]
            score = forest.score(run)
            if score > settings["ml_threshold"]:
                found.append(("ml", "isolation_forest", "all_metrics", f"anomaly score {score:.3f}"))
            key = VERSION, run["scenario_id"], run["run_date"]
            cur.execute("DELETE FROM findings WHERE version = %s AND scenario_id = %s "
                        "AND run_date = %s", key)
            execute_values(cur, "INSERT INTO findings (version, scenario_id, run_date, detector, "
                                "rule, subject, message) VALUES %s", [(*key, *f) for f in found])
    print(f"{name}: {len(judged)} runs checked")


if __name__ == "__main__":
    if sys.argv[1:] != ["april"]:
        sys.exit(__doc__)
    detect(pipeline.connect(), "april", APRIL)
