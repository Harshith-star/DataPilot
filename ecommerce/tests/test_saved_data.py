"""The saved tables against the raw files, read again with Pandas.

Assertions about the test period only say whether figures match, never the figures.
"""
from pathlib import Path

import pandas as pd
import pytest

import load

SPLITS = {"development": ("2017-01-01", "2018-05-01"), "test": ("2018-05-01", "2018-09-01")}


@pytest.fixture(scope="module")
def raw():
    return {t: pd.read_csv(Path(load.RAW_DIR, file), dtype=str, keep_default_na=False)
            for t, (file, _, _) in load.TABLES.items()}


@pytest.fixture(scope="module")
def conn():
    connection = load.connect()
    yield connection
    connection.close()


def one(conn, sql, args=()):
    with conn, conn.cursor() as cur:
        cur.execute(sql, args)
        return cur.fetchone()


def cents(series):
    """Exact totals: money as whole cents."""
    return int((series.astype(float) * 100).round().astype("int64").sum())


@pytest.mark.parametrize("table", list(load.TABLES))
def test_every_row_was_loaded(raw, conn, table):
    assert one(conn, f"SELECT count(*) FROM {table}")[0] == len(raw[table])


def test_one_summary_row_per_order(raw, conn):
    rows, orders = one(conn, "SELECT count(*), count(DISTINCT order_id) FROM order_summary")
    assert rows == orders == raw["orders"]["order_id"].nunique()


@pytest.mark.parametrize("split", list(SPLITS))
def test_split_totals_match_pandas(raw, conn, split):
    first, after = SPLITS[split]
    bought = raw["orders"]["order_purchase_timestamp"]
    ids = set(raw["orders"]["order_id"][(bought >= first) & (bought < after)])
    items = raw["order_items"][raw["order_items"]["order_id"].isin(ids)]
    payments = raw["payments"][raw["payments"]["order_id"].isin(ids)]
    expected = (len(ids), len(items), cents(items["price"]), cents(items["freight_value"]), cents(payments["payment_value"]))
    saved = one(conn, """SELECT count(*), sum(item_count), sum(total_price) * 100, sum(total_freight) * 100,
        sum(total_payment) * 100 FROM order_summary WHERE split = %s""", (split,))
    same = tuple(int(v) for v in saved) == expected
    assert same, f"{split} totals differ"


def test_quality_results_cover_development_only(conn):
    checked, orders = one(conn, """SELECT (SELECT checked FROM quality_results WHERE check_name = 'orders: order_id'),
        (SELECT count(*) FROM order_summary WHERE split = 'development')""")
    assert checked == orders
