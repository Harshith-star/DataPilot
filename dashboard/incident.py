import json

import pandas as pd
import streamlit as st

import data

data.start_page("Incident", "NYC taxi: one flagged run and what the agent concluded. Everything here was saved earlier; "
                "opening this page does not start an investigation.")
runs = data.stop_on_error(data.load_runs)
investigations = data.stop_on_error(data.load_investigations)
flagged = runs[runs["status"] == data.FLAGGED] if len(runs) else runs
if flagged.empty:
    st.info("No runs have been flagged yet.")
    st.stop()

found = {(r["scenario_id"], r["run_date"]): r for _, r in investigations.iterrows()}
investigated = flagged[[k in found for k in zip(flagged["scenario_id"], flagged["run_date"])]]
only = st.toggle("Only runs the agent investigated", value=len(investigated) > 0)
choices = (investigated if only else flagged).sort_values(["run_date", "run"], ascending=[False, True])
if choices.empty:
    st.info("The agent has not investigated any run yet.")
    st.stop()
rows = {r["run"]: r for _, r in choices.iterrows()}


def name(key):
    row = rows[key]
    case = found.get((row["scenario_id"], row["run_date"]))
    state = "not investigated" if case is None else case["decision"] or (
        "waiting for review" if case["diagnosis"] else "no diagnosis")
    return f"{row['run_date']:%a %d %b %Y}, run {key} ({state})"


run = rows[st.selectbox("Flagged run", list(rows), format_func=name)]
scenario, day = run["scenario_id"], run["run_date"]
case = found.get((scenario, day))

st.subheader("What the detector found")
findings = data.stop_on_error(lambda: data.load_findings(scenario, day))
findings["What was found"] = [data.readable(r, m) for r, m in zip(findings["Rule"], findings["What was found"])]
st.dataframe(findings, hide_index=True, width="stretch")

st.subheader("Metrics compared with usual")
metrics, earlier = data.compare(run, runs)
st.dataframe(metrics, hide_index=True, width="stretch")
kind = "weekend days" if day.weekday() >= 5 else "weekdays"
st.caption(f"Usual is the median of {earlier} earlier {kind} in the {data.WINDOW_DAYS} days before this run.")

st.subheader("Agent diagnosis")
if case is None:
    st.info("The agent has not investigated this run.")
    st.stop()
diagnosis = case["diagnosis"]
if not diagnosis:
    st.error(f"This investigation has no diagnosis (status: {case['status']}).")
else:
    with st.container(border=True):
        st.markdown(f"#### {data.CAUSES.get(diagnosis['cause'], data.plain(diagnosis['cause']))}")
        st.markdown(data.plain(diagnosis["explanation"]))
        st.markdown("**Suggested fix**")
        st.markdown(data.plain(diagnosis["suggested_fix"]))
        st.markdown("**Unknowns**")
        st.markdown("\n".join(f"- {data.plain(u)}" for u in diagnosis["unknowns"]) or "The agent listed none.")
    st.caption("Written by an LLM. The quotes below are checked, the reasoning is not.")

steps = data.stop_on_error(lambda: data.load_steps(case["investigation_id"]))
tools = steps[steps["kind"] == "tool"]
if diagnosis:
    st.subheader("Evidence")
    for item in diagnosis["evidence"]:
        quote = " ".join(item["quote"].split())
        real = any(quote in " ".join(o.split()) for o in tools[tools["name"] == item["tool"]]["output"])
        with st.container(border=True):
            st.code(item["quote"], language=None, wrap_lines=True)
            st.markdown(data.plain(item["meaning"]))
            st.caption(f"From `{item['tool']}`. " + ("The quote matches the saved tool output." if real else
                       ":material/warning: This quote is not in the saved tool output."))

st.subheader("Steps")
a, b, c, d = st.columns(4)
a.metric("Tool calls", len(tools))
b.metric("Time", "–" if pd.isna(case["seconds"]) else f"{case['seconds']:.1f} s")
c.metric("Tokens", "–" if pd.isna(case["input_tokens"]) else f"{int(case['input_tokens'] + case['output_tokens']):,}")
d.metric("Estimated cost", "–" if pd.isna(case["cost_usd"]) else f"${case['cost_usd']:.4f}")
if steps.empty:
    st.info("No steps were saved.")
for _, step in steps.iterrows():
    title = {"tool": f"Tool: {step['name']}", "report": "Model: write the diagnosis"}.get(step["kind"], "Model: decide what to do")
    with st.expander(f"{step['step']}. {title} ({step['seconds']:.1f} s)"):
        if step["kind"] == "tool" and step["input"] not in (None, "{}"):
            given = json.loads(step["input"])
            st.code(given.get("sql") or step["input"], language="sql" if "sql" in given else None, wrap_lines=True)
        st.code(step["output"] or "(empty)", language=None, wrap_lines=True)

if diagnosis:
    st.subheader("Review")
    if case["decision"]:
        st.markdown(f"Current decision: **{case['decision']}** on {case['decided_at']:%d %b %Y, %H:%M} UTC. "
                    + (f"Note: {data.plain(case['decision_note'])}" if case["decision_note"] else "No note."))
    with st.form(f"review-{case['investigation_id']}", clear_on_submit=True):
        note = st.text_area("Note (optional)", max_chars=1000)
        left, right, _ = st.columns([1, 1, 4])
        approve = left.form_submit_button("Approve", type="primary")
        reject = right.form_submit_button("Reject")
        st.caption("This only records your decision. It does not fix or re-run anything.")
    if approve or reject:
        decision = "approved" if approve else "rejected"
        if data.stop_on_error(lambda: data.save_decision(case["investigation_id"], decision, note)):
            st.session_state["saved"] = f"Diagnosis {decision}."
            st.rerun()
        st.error("The decision was not saved: this investigation has no diagnosis.")
    if "saved" in st.session_state:
        st.success(st.session_state.pop("saved"))
