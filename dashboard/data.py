"""Reads saved results from PostgreSQL. The only write is a review decision."""
import hashlib
import json
import os
import re
from datetime import date
from pathlib import Path

import pandas as pd
import psycopg2
import streamlit as st

ORIGINAL, COPY = "Original day", "Test copy"
FLAGGED, NOT_FLAGGED, NOT_CHECKED = "Flagged", "Not flagged", "Not checked"
CHECKED_FROM = date(2024, 1, 27)  # first day with saved findings from the final detector
WINDOW_DAYS = 28  # same comparison window as the detector
CAUSES = {"missing_rows": "Missing rows", "renamed_column": "Renamed column",
          "duplicates": "Duplicates", "nulls": "Nulls", "wrong_values": "Wrong values",
          "no_fault_or_unclear": "No fault or unclear"}
METRICS = {  # column: (label, unit)
    "raw_rows": ("Rows received", ""), "raw_invalid_pct": ("Rows removed by cleaning", "%"),
    "duplicate_pct": ("Exact duplicates", "%"), "raw_null_pct": ("Empty cells", "%"),
    "raw_mean_fare": ("Mean fare", "$"), "raw_median_fare": ("Median fare", "$"),
    "raw_mean_distance": ("Mean distance", " mi"), "raw_median_distance": ("Median distance", " mi")}


def query(sql, args=()):
    conn = psycopg2.connect("", connect_timeout=5)
    try:
        conn.set_session(readonly=True)
        with conn.cursor() as cur:
            cur.execute(sql, args)
            return pd.DataFrame(cur.fetchall(), columns=[d.name for d in cur.description])
    finally:
        conn.close()


def run_key(scenario, day):
    """A neutral name: it does not say whether the run is an original day or a test copy."""
    return hashlib.sha1(f"{scenario}|{day}".encode()).hexdigest()[:6]


def load_runs():
    """Every processed run with its findings count from the final detector (v2 rules)."""
    runs = query("""SELECT d.*, 100.0 * raw_duplicates / nullif(raw_rows, 0) AS duplicate_pct,
            coalesce(f.n, 0) AS findings, coalesce(f.rules, '') AS rules
        FROM daily_summary d LEFT JOIN (
            SELECT scenario_id, run_date, count(*) AS n, string_agg(DISTINCT rule, ', ' ORDER BY rule) AS rules
            FROM findings WHERE version = 2 AND detector = 'rules' GROUP BY 1, 2) f
        USING (scenario_id, run_date) ORDER BY run_date, scenario_id""")
    if runs.empty:
        return runs
    runs["duplicate_pct"] = runs["duplicate_pct"].astype(float)
    original = runs["scenario_id"] == "clean"
    runs["source"] = original.map({True: ORIGINAL, False: COPY})
    runs["status"] = NOT_FLAGGED
    runs.loc[original & (runs["run_date"] < CHECKED_FROM), "status"] = NOT_CHECKED
    runs.loc[runs["findings"] > 0, "status"] = FLAGGED
    runs["run"] = [run_key(s, d) for s, d in zip(runs["scenario_id"], runs["run_date"])]
    return runs


def compare(run, runs):
    """The run's metrics against original days of the same type in the 28 days before it."""
    days = pd.to_datetime(runs["run_date"])
    day = pd.Timestamp(run["run_date"])
    past = runs[(runs["source"] == ORIGINAL) & (days < day)
                & (days >= day - pd.Timedelta(days=WINDOW_DAYS))
                & ((days.dt.weekday >= 5) == (day.weekday() >= 5))]
    rows = []
    for column, (label, unit) in METRICS.items():
        old, value = past[column].dropna().astype(float), run[column]
        usual = old.median() if len(old) else None
        def show(v):
            if v is None or pd.isna(v):
                return "not available"
            text = f"{v:,.0f}" if column == "raw_rows" else f"{v:,.2f}"
            return f"${text}" if unit == "$" else text + unit
        change = "not available"
        if usual is not None and not pd.isna(value):
            change = (f"{value - usual:+.2f} points" if unit == "%"
                      else f"{100 * (value - usual) / usual:+.1f}%" if usual else "not available")
        rows.append({"Metric": label, "This run": show(value), "Usual": show(usual), "Change": change,
                     "Earlier range": f"{show(old.min())} to {show(old.max())}" if len(old) else "not available"})
    return pd.DataFrame(rows), len(past)


def load_findings(scenario, day):
    return query("""SELECT rule AS "Rule", subject AS "Column or metric", message AS "What was found"
        FROM findings WHERE version = 2 AND detector = 'rules' AND (scenario_id, run_date) = (%s, %s)
        ORDER BY 1, 2""", (scenario, day))


def readable(rule, message):
    """Reword a saved null_pct message for display. Anything else is returned as it is."""
    found = re.match(r"(\w+) is ([\d.]+), usually ([\d.]+) over", message) if rule == "null_pct" else None
    if not found:
        return message
    column, now, usual = found[1], float(found[2]), float(found[3])
    return f"{now:.10g}% of {column} values are empty, usually {usual:.10g}%"


def load_investigations():
    """The newest finished attempt for each run, or the newest attempt if none finished."""
    return query("""SELECT DISTINCT ON (scenario_id, run_date) * FROM investigations
        ORDER BY scenario_id, run_date, (status = 'done') DESC, investigation_id DESC""")


def load_steps(investigation):
    return query("SELECT * FROM investigation_steps WHERE investigation_id = %s ORDER BY step",
                 (int(investigation),))


def save_decision(investigation, decision, note):
    """Record approved or rejected on one investigation. Returns False if it has no diagnosis."""
    if decision not in ("approved", "rejected"):
        raise ValueError(decision)
    conn = psycopg2.connect("", connect_timeout=5)
    try:
        with conn, conn.cursor() as cur:
            cur.execute("""UPDATE investigations SET decision = %s, decision_note = %s, decided_at = now()
                WHERE investigation_id = %s AND diagnosis IS NOT NULL""",
                        (decision, note.strip() or None, int(investigation)))
            return cur.rowcount == 1
    finally:
        conn.close()


def load_saved(name):
    """Saved totals: evaluation.json or ecommerce.json."""
    return json.loads(Path(os.environ.get("SAVED_DIR", "/demo"), name).read_text())


def plain(text):
    """Escape Markdown, so saved log or model text is shown as text and never rendered."""
    return re.sub(r"([!-/:-@\[-`{-~])", r"\\\1", str(text))


def start_page(title, caption):
    st.title(title)
    if os.environ.get("DEMO"):
        st.info("Demo with saved results. Decisions are kept only until the demo is stopped.")
    st.caption(caption)


def stop_on_error(load):
    """Run load(); if saved results cannot be read, say so and stop the page."""
    try:
        return load()
    except psycopg2.OperationalError:
        st.error("The database cannot be reached. Check that the db service is running, then reload.")
    except psycopg2.errors.UndefinedTable:
        st.error("The database has no DataPilot tables yet. Run the pipeline first.")
    except (OSError, ValueError, KeyError):
        st.error("The saved results file is missing or damaged. See the README for how to rebuild it.")
    st.stop()
