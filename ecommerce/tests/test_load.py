from datetime import datetime
from decimal import Decimal as Dec

import pytest

import load
from conftest import D, E, GOOD


def test_order_summary_has_the_known_answers(spark, write, query):
    counts = load.load(write())
    assert counts == {**{t: len(rows) for t, rows in GOOD.items()}, "order_summary": 2}
    rows = query("""SELECT order_id, split, customer_id, status, item_count, total_price, total_freight, total_payment,
        payment_type, payment_type_count, product_weight_g, purchased_at, approved_at, handed_to_carrier_at,
        delivered_at, estimated_delivery_at FROM order_summary ORDER BY 1""")
    times = (datetime(2017, 5, 1, 10), datetime(2017, 5, 1, 11), datetime(2017, 5, 2, 9), datetime(2017, 5, 5, 9),
             datetime(2017, 6, 1))
    # o1 has 3 items and 2 payments: a plain join would give 6 rows and double or triple the totals.
    assert rows == [
        ("o1", "development", "c1", "delivered", 3, Dec("25.25"), Dec("3.25"), Dec("28.50"), "credit_card", 2, 1600, *times),
        ("o2", "development", "c2", "delivered", 1, Dec("100.00"), Dec("9.99"), Dec("109.99"), "boleto", 1, 1000, *times)]
    assert query("SELECT customer_zip_code_prefix FROM customers WHERE customer_id = 'c1'") == [("01001",)]


def test_order_without_items_or_payments_is_kept(spark, write, query):
    load.load(write(orders=[["o3", "c1", "canceled", D, "", "", "", E]]))
    assert query("""SELECT item_count, total_price, total_freight, total_payment, payment_type, payment_type_count,
        product_weight_g, approved_at FROM order_summary WHERE order_id = 'o3'""") == [(0, None, None, None, None, 0, None, None)]


def test_duplicate_keys_load_but_do_not_change_the_totals(spark, write, query):
    before_files = write()
    load.load(before_files)
    before = query("SELECT * FROM order_summary ORDER BY 1")
    counts = load.load(write(**{t: [rows[0]] for t, rows in GOOD.items()}))
    assert counts["orders"] == 3 and counts["order_items"] == 5 and counts["payments"] == 4
    assert query("SELECT * FROM order_summary ORDER BY 1") == before


def test_unknown_weight_is_not_counted_as_zero(spark, write, query):
    load.load(write(order_items=[["o2", 2, "p3", "s1", E, "1.00", "0.00"], ["o1", 4, "missing", "s1", E, "1.00", "0.00"]],
                    products=[["p3", "", "", "", "", "", "", "", ""]]))
    assert query("SELECT item_count, product_weight_g FROM order_summary ORDER BY order_id") == [(4, None), (2, None)]


@pytest.mark.parametrize("purchased, split", [
    ("2016-12-31 23:59:59", "excluded"), ("2017-01-01 00:00:00", "development"), ("2018-04-30 23:59:59", "development"),
    ("2018-05-01 00:00:00", "test"), ("2018-08-31 23:59:59", "test"), ("2018-09-01 00:00:00", "excluded")])
def test_split_edges(spark, purchased, split):
    from pyspark.sql import functions as F
    frame = spark.sql(f"SELECT timestamp_ntz'{purchased}' AS t")
    assert frame.select(load.split_of(F.col("t"))).first()[0] == split


def test_rerun_adds_no_rows(spark, write, query):
    folder = write()
    first = load.load(folder)
    saved = {t: query(f"SELECT * FROM {t} ORDER BY 1, 2") for t in first}
    assert load.load(folder) == first
    assert {t: query(f"SELECT * FROM {t} ORDER BY 1, 2") for t in first} == saved


@pytest.mark.parametrize("bad", [["o1", 9, "p1", "s1", E, "ten", "1.00"], ["o1", "x", "p1", "s1", E, "1.00", "1.00"],
                                 ["o1", 9, "p1", "s1", "01/05/2017", "1.00", "1.00"]])
def test_value_of_the_wrong_type_stops_the_load_and_keeps_the_old_tables(spark, write, query, bad):
    load.load(write())
    with pytest.raises(Exception, match="(?i)malformed"):
        load.load(write(order_items=[bad]))
    assert query("SELECT count(*) FROM order_items") == [(4,)] and query("SELECT count(*) FROM order_summary") == [(2,)]


def test_renamed_column_stops_the_load(spark, write, tmp_path):
    folder = write()
    path = tmp_path / "olist_sellers_dataset.csv"
    path.write_text(path.read_text().replace("seller_city", "city"))
    with pytest.raises(Exception, match="(?i)header"):
        load.read(spark, "sellers", folder).collect()
