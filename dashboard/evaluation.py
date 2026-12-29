import altair as alt
import pandas as pd
import streamlit as st

import charts
import data

data.start_page("Evaluation", "Saved scores. Faults and delivery logs are simulated, and the test sets are small.")
result = data.stop_on_error(data.load_evaluation)
colour = charts.colours()


def bars(rows, first, second):
    """Share correct per row for two named series. rows: [(label, series, right, total)]"""
    frame = pd.DataFrame(rows, columns=["label", "series", "right", "total"])
    frame["share"] = frame["right"] / frame["total"]
    frame["count"] = [f"{r} of {t}" for r, t in zip(frame["right"], frame["total"])]
    order = list(dict.fromkeys(frame["label"]))
    base = alt.Chart(frame).encode(
        y=alt.Y("label:N", sort=order, title=None, axis=alt.Axis(ticks=False, domain=False, labelLimit=200, labelPadding=8),
                scale=alt.Scale(paddingInner=0.35)),
        yOffset=alt.YOffset("series:N", sort=[first, second], scale=alt.Scale(paddingInner=0.15)),
        x=alt.X("share:Q", title=None, scale=alt.Scale(domain=[0, 1]), axis=alt.Axis(format="%", tickCount=5)),
        tooltip=[alt.Tooltip("label:N", title="Type"), alt.Tooltip("series:N", title="Method"),
                 alt.Tooltip("count:N", title="Correct")])
    bar = base.mark_bar(cornerRadiusEnd=4).encode(color=alt.Color(
        "series:N", title=None, sort=[first, second],
        scale=alt.Scale(domain=[first, second], range=[colour["first"], colour["second"]])))
    charts.show(bar.properties(height=52 * len(order) + 40), colour)


def split(text):
    return tuple(int(n) for n in text.split("/"))


try:
    detector, agent = result["detector"], result["agent"]
    v1, v2 = (next(r for r in detector if r["version"] == v and r["method"] == "rules") for v in (1, 2))

    st.header("Detector: version 1 and version 2")
    st.caption(f"Rules only. Version 1 was tested on {v1['month']}, version 2 on {v2['month']}. The months and faults "
               "differ, so this is not a like-for-like comparison.")
    a, b, c = st.columns(3)
    a.metric("Clean days wrongly flagged, v2", f"{v2['false_alarms']} of {v2['clean_days']}")
    a.caption(f"Version 1: {v1['false_alarms']} of {v1['clean_days']}")
    b.metric("Faults caught, v2", f"{v2['recall']:.0%}")
    b.caption(f"Version 1: {v1['recall']:.0%}, but it flagged most clean days too")
    c.metric("Precision, v2", f"{v2['precision']:.0%}")
    c.caption(f"Version 1: {v1['precision']:.0%}")
    table = pd.DataFrame([{
        "Version": f"v{r['version']}", "Method": {"rules": "Rules", "ML": "ML (Isolation Forest)", "rules + ML": "Rules + ML"}[r["method"]],
        "Tested on": r["month"], "Precision": r["precision"], "Recall": r["recall"], "F1": r["f1"],
        "False alarms": f"{r['false_alarms']} of {r['clean_days']}", "New-finding recall": r["new_finding_recall"],
        "Used": {(2, "rules"): "Final detector"}.get((r["version"], r["method"]), "Experiment" if r["version"] == 2 else "Replaced")}
        for r in detector])
    st.dataframe(table, hide_index=True, width="stretch", column_config={
        k: st.column_config.NumberColumn(k, format="%.2f") for k in ("Precision", "Recall", "F1", "New-finding recall")})
    st.caption("New-finding recall counts a fault only if it caused a relevant finding that the original day did not have. "
               "ML added nothing useful on the tuning data, so it is not in the final detector.")
    st.subheader("Faults caught, by type")
    faults = [f for f in data.CAUSES if f in v2["recall_by_fault"]]
    bars([(data.CAUSES[f], name, *split(r["recall_by_fault"][f])) for f in faults
          for name, r in (("Version 1", v1), ("Version 2", v2))], "Version 1", "Version 2")
    st.dataframe(pd.DataFrame([{"Fault": data.CAUSES[f], "Version 1": v1["recall_by_fault"][f],
                                "Version 2": v2["recall_by_fault"][f]} for f in faults]), hide_index=True)

    st.header("Agent and simple baseline")
    st.caption("The baseline turns the detector's finding straight into a cause, with no LLM and no logs. Both were scored "
               "on the same runs: the detected April faults and 3 clean days the rules had flagged.")
    a, b, c, d = st.columns(4)
    a.metric("Agent, correct cause", agent["agent"].replace("/", " of "))
    b.metric("Baseline, correct cause", agent["baseline"].replace("/", " of "))
    c.metric("Quotes found in tool output", agent["evidence_matched"].replace("/", " of "))
    d.metric("Average time and cost", f"{agent['average_seconds']:.0f} s, ${agent['average_cost_usd']:.4f}")
    st.subheader("Correct cause, by type")
    types = [t for t in data.CAUSES if t in agent["by_type"]]
    names = {**data.CAUSES, "no_fault_or_unclear": "No fault (clean days)"}
    bars([(names[t], name, *split(agent["by_type"][t][key])) for t in types
          for name, key in (("Agent", "agent"), ("Baseline", "baseline"))], "Agent", "Baseline")
    st.dataframe(pd.DataFrame([{"True cause": names[t], "Agent": agent["by_type"][t]["agent"],
                                "Baseline": agent["by_type"][t]["baseline"]} for t in types]), hide_index=True)

    st.header("Limitations")
    st.markdown("\n".join(f"- {data.plain(text)}" for text in result["limitations"]))
except (KeyError, StopIteration, ValueError, TypeError):
    st.error("The saved evaluation file is incomplete. See the README for how to rebuild it.")
