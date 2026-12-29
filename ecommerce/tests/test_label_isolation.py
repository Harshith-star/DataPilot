"""Run in the ecommerce service, where the detectors run."""
from pathlib import Path

import load

CODE = Path(__file__).parents[1]


def test_detector_container_has_no_labels():
    assert not Path("/data/olist_evaluation").exists()
    names = [p.name for p in Path("/data").rglob("*")] + [p.name for p in CODE.rglob("*")]
    assert "detectors.py" in names and not [n for n in names if n.startswith(("labels_", "report_"))]


def test_detector_code_does_not_use_the_injector_or_labels():
    for name in ("detectors.py", "features.py"):
        code = (CODE / name).read_text()
        assert not [w for w in ("import faults", "from faults", "import compare", "from compare", "LABEL_DIR", "labels_",
                                "olist_evaluation", "read_csv") if w in code]


def test_database_does_not_say_which_cases_are_faulty(schema):
    conn = load.connect()
    with conn, conn.cursor() as cur:
        cur.execute("""SELECT column_name FROM information_schema.columns WHERE table_schema = %s
            AND table_name IN ('anomaly_orders', 'anomaly_items', 'anomaly_scores')""", (schema,))
        columns = {c for c, in cur.fetchall()}
    conn.close()
    assert columns == {"case_set", "case_id", "customer_state", "total_payment", "installments", "item", "price", "freight",
                       "weight_g", "category", "seller_state", "rules", "ml"}  # no order ID, fault or severity
