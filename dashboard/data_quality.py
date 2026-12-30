import pandas as pd
import streamlit as st

import data

AREAS = {"links": "Links between tables", "duplicates": "Duplicates", "nulls": "Missing values",
         "negative": "Negative values", "dates": "Date order", "payments": "Payments"}

data.start_page("Data quality", "Olist e-commerce: checks on Brazilian online orders. Saved totals only.")
result = data.stop_on_error(lambda: data.load_saved("ecommerce.json"))


def quality_table(rows):
    st.dataframe(pd.DataFrame([{"Area": AREAS[r["area"]], "Check": r["check_name"], "Found": r["found"],
                                "Out of": r["checked"], "Share": 100 * r["found"] / r["checked"] if r["checked"] else None}
                               for r in rows]), hide_index=True, width="stretch", height=35 * len(rows) + 38, column_config={
        "Found": st.column_config.NumberColumn(format="localized"), "Out of": st.column_config.NumberColumn(format="localized"),
        "Share": st.column_config.NumberColumn(format="%.2f%%")})


try:
    quality = result["quality"]
    st.caption("The checks cover orders bought from January 2017 to April 2018. These are problems in the original data, "
               "not simulated ones.")
    faults = [r for r in quality if r["kind"] == "fault"]
    bad = [r for r in faults if r["found"]]
    a, b = st.columns(2)
    a.metric("Checks with problems", f"{len(bad)} of {len(faults)}")
    b.metric("Orders loaded", f"{result['rows']['orders']:,}")
    quality_table(bad)
    st.subheader("Information only")
    st.caption("These are not counted as faults. For example, a canceled order may have no items.")
    quality_table([r for r in quality if r["kind"] == "info" and r["found"]])
    with st.expander(f"The {len(faults) - len(bad)} checks that found nothing"):
        quality_table([r for r in faults if not r["found"]])

    st.caption(f"Data: {data.plain(result['credit'])}. Non-commercial use only.")
except (KeyError, ValueError, TypeError, AttributeError, ZeroDivisionError):
    st.error("The saved e-commerce file is incomplete. See the README for how to rebuild it.")
