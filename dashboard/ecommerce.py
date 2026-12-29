import pandas as pd
import streamlit as st

import charts
import data

AREAS = {"links": "Links between tables", "duplicates": "Duplicates", "nulls": "Missing values",
         "negative": "Negative values", "dates": "Date order", "payments": "Payments"}
METHODS = {"rules": "Rules", "ml": "Isolation Forest", "rules + ml": "Rules + forest"}
FAULTS = {"freight_high": "Freight too high", "price_wrong": "Price wrong", "weight_unit": "Weight wrong",
          "payment_mismatch": "Payment mismatch", "freight_weight_misfit": "Freight and weight do not fit"}

data.start_page("E-commerce", "A second experiment, on Brazilian online orders from Olist. Saved totals only. "
                "The faulty orders are simulated.")
result = data.stop_on_error(lambda: data.load_saved("ecommerce.json"))


def quality_table(rows):
    st.dataframe(pd.DataFrame([{"Area": AREAS[r["area"]], "Check": r["check_name"], "Found": r["found"],
                                "Out of": r["checked"], "Share": 100 * r["found"] / r["checked"] if r["checked"] else None}
                               for r in rows]), hide_index=True, width="stretch", height=35 * len(rows) + 38, column_config={
        "Found": st.column_config.NumberColumn(format="localized"), "Out of": st.column_config.NumberColumn(format="localized"),
        "Share": st.column_config.NumberColumn(format="%.2f%%")})


try:
    test, quality = result["test"], result["quality"]
    rules, forest, tuned = test["methods"]["rules"], test["methods"]["ml"], result["tuning"]["caught"]

    st.header("Can ML find faulty orders better than rules?")
    st.markdown(f"**No.** At the same limit, the rules caught {rules['caught']} of {test['faults']} faults and the "
                f"Isolation Forest caught {forest['caught']}. The final detector uses rules only, because the forest did not help "
                f"on the tuning data: rules alone caught {tuned['rules']} of {result['tuning']['faults']} faults, and rules "
                f"with the forest caught {tuned['rules + ml']}.")
    a, b, c, d = st.columns(4)
    a.metric("Faults caught, rules", f"{rules['recall']:.0%}")
    b.metric("Faults caught, forest", f"{forest['recall']:.0%}")
    c.metric("Clean orders flagged a day, rules", f"{rules['clean_flagged_per_day']:.1f}")
    d.metric("Clean orders flagged a day, forest", f"{forest['clean_flagged_per_day']:.1f}")
    st.dataframe(pd.DataFrame([{
        "Method": label, "Faults caught": f"{m['caught']} of {test['faults']}", "Recall": 100 * m["recall"],
        "Clean orders flagged": m["clean_flagged"], "Share of clean": 100 * m["clean_flagged_share"],
        "Precision": 100 * m["precision"], "PR-AUC": f"{test['pr_auc'][key]:.2f}" if key in test["pr_auc"] else "Not measured",
        "Used": "Final detector" if key == "rules" else "Experiment"}
        for key, label in METHODS.items() for m in [test["methods"][key]]]), hide_index=True, width="stretch", column_config={
            "Recall": st.column_config.NumberColumn(format="%.0f%%"), "Precision": st.column_config.NumberColumn(format="%.0f%%"),
            "Share of clean": st.column_config.NumberColumn(format="%.2f%%")})
    st.caption(f"Tested once on May to August 2018: {test['clean']:,} clean orders and {test['faults']} faulty copies, a fault "
               f"rate of {test['fault_rate']:.1%}. Each method was tuned on January to April to flag at most 1% of clean "
               "orders.")
    o = test["overlap"]
    st.markdown(f"Both methods caught {o['both']} faults and neither caught {o['neither']}. Only the rules caught "
                f"{o['rules_only']}, and only the forest caught {o['ml_only']}.")

    st.subheader("Faults caught, by type")
    share = {f: {m: (sum(test["methods"][m]["by_type"][f].values()), test["faults"] // len(FAULTS)) for m in ("rules", "ml")}
             for f in FAULTS}
    charts.bars([(FAULTS[f], METHODS[m], *share[f][m]) for f in FAULTS for m in ("rules", "ml")], "Rules", "Isolation Forest")
    each = test["faults"] // len(FAULTS) // 4
    st.dataframe(pd.DataFrame([{"Fault": FAULTS[f], "Method": METHODS[m],
                                **{f"Severity {s}": f"{n}/{each}" for s, n in test["methods"][m]["by_type"][f].items()},
                                "All": "{}/{}".format(*share[f][m])} for f in FAULTS for m in ("rules", "ml")]),
                 hide_index=True, width="stretch")
    st.caption("Severity 1 is subtle and 4 is obvious.")

    st.header("Data quality")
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

    st.header("Limitations")
    st.markdown("\n".join(f"- {data.plain(text)}" for text in result["limitations"]))
    st.caption(f"Data: {data.plain(result['credit'])}. Non-commercial use only.")
except (KeyError, ValueError, TypeError, AttributeError, ZeroDivisionError):
    st.error("The saved e-commerce file is incomplete. See the README for how to rebuild it.")
