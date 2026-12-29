"""Colours and shared chart settings, for the light and dark themes."""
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
