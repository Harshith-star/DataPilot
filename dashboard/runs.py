import altair as alt
import streamlit as st

import charts
import data

data.start_page("Runs", "NYC taxi: daily trip loads, January to April 2024. Flags come from the final detector: "
                "the version 2 rules.")
runs = data.stop_on_error(data.load_runs)
if runs.empty:
    st.info("No runs have been processed yet.")
    st.stop()

first, last = runs["run_date"].min(), runs["run_date"].max()
a, b, c = st.columns([2, 2, 2])
dates = a.date_input("Dates", (first, last), min_value=first, max_value=last)
source = b.selectbox("Runs", ["Original days", "Test copies", "Both"],
                     help="Test copies are real days with a simulated fault added.")
status = c.multiselect("Status", [data.FLAGGED, data.NOT_FLAGGED, data.NOT_CHECKED], placeholder="All")
if len(dates) != 2:
    st.info("Choose an end date.")
    st.stop()

wanted = {"Original days": [data.ORIGINAL], "Test copies": [data.COPY]}.get(source, [data.ORIGINAL, data.COPY])
shown = runs[runs["run_date"].between(*dates) & runs["source"].isin(wanted)]
if status:
    shown = shown[shown["status"].isin(status)]
if shown.empty:
    st.info("No runs match these filters.")
    st.stop()

one, two, three = st.columns(3)
one.metric("Runs shown", len(shown))
two.metric("Flagged", int((shown["status"] == data.FLAGGED).sum()))
three.metric("Median rows per run", f"{shown['raw_rows'].median():,.0f}")

st.subheader("Rows received per day")
colour = charts.colours()
plot = shown[["run_date", "raw_rows", "source", "status", "rules", "run"]].copy()
plot["run_date"] = plot["run_date"].astype(str)
plot["rules"] = plot["rules"].replace("", "none")
base = alt.Chart(plot).encode(
    x=alt.X("run_date:T", title=None, axis=alt.Axis(format="%d %b", grid=False, tickCount=8)),
    y=alt.Y("raw_rows:Q", title="Rows", axis=alt.Axis(format="~s", tickCount=5), scale=alt.Scale(zero=True)),
    tooltip=[alt.Tooltip("run_date:T", title="Date", format="%a %d %b %Y"),
             alt.Tooltip("raw_rows:Q", title="Rows", format=","), alt.Tooltip("source:N", title="Run"),
             alt.Tooltip("status:N", title="Status"), alt.Tooltip("rules:N", title="Rules")])
layers = []
if not status and data.ORIGINAL in wanted:  # a line across filtered-out days would mislead
    layers.append(base.transform_filter(alt.datum.source == data.ORIGINAL)
                  .mark_line(strokeWidth=2, color=colour["first"]))
kind = alt.Scale(domain=[data.FLAGGED, "Not flagged or not checked"], range=[colour["second"], colour["first"]])
layers.append(base.transform_calculate(
    kind=f"datum.status == '{data.FLAGGED}' ? '{data.FLAGGED}' : 'Not flagged or not checked'")
    .mark_point(filled=True, opacity=1, stroke=colour["surface"], strokeWidth=1).encode(
        color=alt.Color("kind:N", scale=kind, title=None),
        shape=alt.Shape("kind:N", title=None, scale=alt.Scale(domain=kind.domain, range=["triangle-up", "circle"])),
        size=alt.condition(alt.datum.status == data.FLAGGED, alt.value(170), alt.value(45)),
        order=alt.Order("kind:N", sort="descending")))
charts.show(alt.layer(*layers).properties(height=340), colour)
st.caption("Triangles are flagged runs. A test copy is a real day with a simulated fault added. "
           f"Days before {data.CHECKED_FROM:%d %B} have no saved findings from this detector, "
           "mostly because it needs enough earlier days to compare with.")

st.subheader("Runs")
table = shown.sort_values(["run_date", "source"], ascending=[False, True])
st.dataframe(table[["run_date", "source", "status", "rules", "findings", "raw_rows", "clean_rows", "raw_invalid_pct"]],
             hide_index=True, width="stretch", column_config={
    "run_date": st.column_config.DateColumn("Date", format="ddd D MMM YYYY"), "source": "Run", "status": "Status",
    "raw_rows": st.column_config.NumberColumn("Rows received", format="localized"),
    "clean_rows": st.column_config.NumberColumn("Rows after cleaning", format="localized"),
    "raw_invalid_pct": st.column_config.NumberColumn("Removed by cleaning", format="%.1f%%"),
    "findings": "Findings", "rules": "Rules that fired"})
