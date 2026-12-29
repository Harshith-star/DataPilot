import load
import quality
from conftest import D, E, GOOD

A, C, V = "2017-05-01 11:00:00", "2017-05-02 09:00:00", "2017-05-05 09:00:00"


def results(folder):
    load.load(folder)
    conn = load.connect()
    found = quality.run(conn)
    with conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM quality_results ORDER BY position")
        assert cur.fetchall() == found
    conn.close()
    return {name: (bad, kind) for _, _, name, kind, bad, _ in found}


def problems(folder):
    return {name: bad for name, (bad, _) in results(folder).items() if bad}


def test_good_data_has_no_problems(spark, schema, write):
    assert problems(write()) == {}


def test_missing_links(spark, schema, write):
    folder = write(orders=[["o3", "nobody", "shipped", D, A, C, "", E], ["o4", "c1", "canceled", D, "", "", "", E],
                           ["o5", "c1", "unavailable", D, A, "", "", E]],
                   order_items=[["o3", 1, "no-product", "no-seller", E, "1.00", "0.00"], ["ghost", 1, "p1", "s1", E, "1.00", "0.00"]],
                   payments=[["ghost", 1, "boleto", 1, "1.00"], ["o5", 1, "boleto", 1, "1.00"]])
    found = results(folder)
    assert {k: v for k, v in found.items() if v[0]} == {
        "orders: customer_id not in customers": (1, "fault"),
        "order_items: product_id not in products": (1, "fault"),
        "order_items: seller_id not in sellers": (1, "fault"),
        "order_items: order_id not in orders (whole file, no date)": (1, "fault"),
        "payments: order_id not in orders (whole file, no date)": (1, "fault"),
        "orders with no items, canceled or unavailable": (2, "info"),  # reported, but not a fault
        "orders with no payments, canceled or unavailable": (1, "info"),
        "orders with no payments, other statuses": (1, "fault"),
        "orders: order_approved_at, not expected yet": (1, "info"),
        "orders: order_delivered_carrier_date, not expected yet": (2, "info"),
        "orders: order_delivered_customer_date, not expected yet": (3, "info")}


def test_order_with_no_items_is_a_fault_for_other_statuses(spark, schema, write):
    assert problems(write(orders=[["o3", "c1", "delivered", D, A, C, V, E]], payments=[["o3", 1, "boleto", 1, "1.00"]])) == {
        "orders with no items, other statuses": 1}


def test_created_order_with_no_items_and_carrier_before_approval_are_information_only(spark, schema, write):
    found = results(write(orders=[["o3", "c1", "created", D, "", "", "", E], ["o4", "c1", "delivered", D, C, A, V, E]],
                          order_items=[["o4", 1, "p1", "s1", E, "1.00", "0.00"]],
                          payments=[[o, 1, "boleto", 1, "1.00"] for o in ("o3", "o4")]))
    assert found["orders with no items, created"] == (1, "info")
    assert found["handed to carrier before approval"] == (1, "info")
    assert not [name for name, (bad, kind) in found.items() if bad and kind == "fault"]


def test_duplicate_keys(spark, schema, write):
    found = problems(write(**{t: [rows[0], rows[0]] for t, rows in GOOD.items()}))
    assert found == {f"{t}: extra rows with the same {' + '.join(key)}": 2 for t, key in quality.KEYS.items()}


def test_nulls_and_negatives(spark, schema, write):
    found = problems(write(
        orders=[["o3", "c1", "delivered", D, "", "", "", E]],
        order_items=[["o3", 1, "p3", "s1", "", "-5.00", "-1.00"]], payments=[["o3", 1, "", -1, "-6.00"]],
        products=[["p3", "", 10, 20, 1, -300, 10, 10, 10]]))
    assert found == {
        "orders: order_approved_at, status says it happened": 1,
        "orders: order_delivered_carrier_date, status says it happened": 1,
        "orders: order_delivered_customer_date, status says it happened": 1,
        "order_items: shipping_limit_date": 1, "payments: payment_type": 1, "products: product_category_name": 1,
        "order_items: price below 0": 1, "order_items: freight_value below 0": 1,
        "payments: payment_value below 0": 1, "payments: payment_installments below 0": 1,
        "products: product_weight_g below 0": 1}


def test_impossible_dates(spark, schema, write):
    early = "2017-04-01 00:00:00"
    items = [[o, 1, "p1", "s1", E, "1.00", "0.00"] for o in ("o3", "o4", "o5")]
    pays = [[o, 1, "boleto", 1, "1.00"] for o in ("o3", "o4", "o5")]
    found = problems(write(orders=[["o3", "c1", "delivered", D, early, C, V, early],  # approved, estimated too early
                                   ["o4", "c1", "delivered", D, C, A, V, E],          # carrier before approval
                                   ["o5", "c1", "delivered", D, A, C, early, E]],     # delivered too early
                           order_items=items, payments=pays))
    assert found == {"approved before purchase": 1, "estimated delivery before purchase": 1,
                     "handed to carrier before approval": 1, "delivered before purchase": 1,
                     "delivered before handed to carrier": 1}


def test_payment_mismatch_allows_one_cent(spark, schema, write):
    name = "payment differs from price + freight by more than 0.01"
    orders = [[o, "c1", "delivered", D, A, C, V, E] for o in ("o3", "o4", "o5")]
    items = [[o, 1, "p1", "s1", E, "10.00", "1.00"] for o in ("o3", "o4", "o5")]
    pays = [["o3", 1, "boleto", 1, "11.01"], ["o4", 1, "boleto", 1, "11.02"], ["o5", 1, "boleto", 1, "10.00"]]
    assert problems(write(orders=orders, order_items=items, payments=pays)) == {name: 2}


def test_only_the_development_period_is_checked(spark, schema, write):
    later = "2018-06-01 10:00:00"
    bad = ["o3", "nobody", "delivered", later, D, D, D, D]
    assert problems(write(orders=[bad, bad], order_items=[["o3", 1, "none", "none", "", "-1.00", "-1.00"]],
                          payments=[["o3", 1, "", 1, "-9.00"]])) == {}
