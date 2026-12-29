"""Colours and shared chart settings, for the light and dark themes."""
import altair as alt
import pandas as pd
import streamlit as st

LIGHT = {"first": "#257de0", "second": "#f47230", "ink": "#191919", "muted": "#666666",
         "grid": "#e6e6e6", "surface": "#ffffff"}
DARK = {"first": "#338ced", "second": "#e76624", "ink": "#efefef", "muted": "#9c9c9c",
        "grid": "#333333", "surface": "#0e1117"}


def colours():
    return DARK if st.context.theme.type == "dark" else LIGHT


def show(chart, c):
    st.altair_chart(chart.configure_axis(gridColor=c["grid"], domainColor=c["grid"], tickColor=c["grid"],
                                         labelColor=c["muted"], titleColor=c["muted"])
                    .configure_legend(labelColor=c["ink"], titleColor=c["muted"], orient="top")
                    .configure_view(strokeWidth=0), width="stretch", theme=None)


def bars(rows, first, second):
    """Share correct per row for two named series. rows: [(label, series, right, total)]"""
    colour = colours()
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
    show(bar.properties(height=52 * len(order) + 40), colour)
