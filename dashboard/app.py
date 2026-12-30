"""DataPilot dashboard. Shows saved results only; it never calls the LLM."""
import streamlit as st

st.set_page_config(page_title="DataPilot", layout="wide")
st.navigation({  # each page's address comes from its file name
    "NYC Taxi": [
        st.Page("runs.py", title="Runs", icon=":material/timeline:", default=True),
        st.Page("incident.py", title="Incident", icon=":material/search:"),
        st.Page("evaluation.py", title="Evaluation", icon=":material/fact_check:"),
    ],
    "E-commerce": [
        st.Page("data_quality.py", title="Data quality", icon=":material/checklist:"),
        st.Page("ecommerce.py", title="Rules vs ML", icon=":material/shopping_cart:"),
    ],
}).run()
