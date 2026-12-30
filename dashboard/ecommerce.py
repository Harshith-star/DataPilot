import pandas as pd
import streamlit as st

import charts
import data

METHODS = {"rules": "Rules", "ml": "Isolation Forest", "rules + ml": "Rules + forest"}
FAULTS = {"freight_high": "Freight too high", "price_wrong": "Price wrong", "weight_unit": "Weight wrong",
          "payment_mismatch": "Payment mismatch", "freight_weight_misfit": "Freight and weight do not fit"}

data.start_page("Rules vs ML", "Olist e-commerce: an experiment on Brazilian online orders. Saved totals only. "
                "The faulty orders are simulated.")
result = data.stop_on_error(lambda: data.load_saved("ecommerce.json"))


try:
    test = result["test"]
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

    st.header("Limitations")
    st.markdown("\n".join(f"- {data.plain(text)}" for text in result["limitations"]))
    st.caption(f"Data: {data.plain(result['credit'])}. Non-commercial use only.")
except (KeyError, ValueError, TypeError, AttributeError, ZeroDivisionError):
    st.error("The saved e-commerce file is incomplete. See the README for how to rebuild it.")
