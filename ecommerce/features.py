"""Order features for the anomaly experiment. All reference values come from 2017."""
import numpy as np
import pandas as pd

import load

PERIODS = {"fit": ("2017-01-01", "2018-01-01"), "tuning": ("2018-01-01", "2018-05-01"),
           "test": ("2018-05-01", "2018-09-01")}
FEATURES = ["total_price", "total_freight", "freight_ratio", "weight_g", "freight_per_kg", "item_count",
            "installments", "payment_gap", "same_state", "price_vs_category"]
ORDER_COLUMNS = ["case_id", "customer_state", "total_payment", "installments"]
ITEM_COLUMNS = ["case_id", "item", "price", "freight", "weight_g", "category", "seller_state"]


def select(conn, sql, args=()):
    with conn, conn.cursor() as cur:
        cur.execute(sql, args)
        return pd.DataFrame(cur.fetchall(), columns=[d.name for d in cur.description])


def load_period(conn, name):
    """(orders, items) bought in one period. Orders with no items or no payment have no features."""
    where = "s.purchased_at >= %s AND s.purchased_at < %s AND s.item_count > 0 AND s.total_payment IS NOT NULL"
    orders = select(conn, f"""SELECT s.order_id AS case_id, c.customer_state, s.total_payment::float8,
            (SELECT max(payment_installments) FROM payments p WHERE p.order_id = s.order_id) AS installments
        FROM order_summary s LEFT JOIN customers c USING (customer_id) WHERE {where} ORDER BY 1""", PERIODS[name])
    items = select(conn, f"""SELECT i.order_id AS case_id, i.order_item_id AS item, i.price::float8,
            i.freight_value::float8 AS freight, p.product_weight_g::float8 AS weight_g,
            p.product_category_name AS category, e.seller_state
        FROM order_summary s JOIN order_items i USING (order_id) LEFT JOIN products p USING (product_id)
        LEFT JOIN sellers e USING (seller_id) WHERE {where} ORDER BY 1, 2""", PERIODS[name])
    if orders["case_id"].duplicated().any() or items.duplicated(["case_id", "item"]).any():
        raise ValueError("A join multiplied rows")
    return orders, items


def load_cases(conn, case_set):
    """(orders, items) of a mixed set of real orders and faulty copies."""
    return (select(conn, f"SELECT {', '.join(ORDER_COLUMNS)} FROM anomaly_orders WHERE case_set = %s ORDER BY 1", (case_set,)),
            select(conn, f"SELECT {', '.join(ITEM_COLUMNS)} FROM anomaly_items WHERE case_set = %s ORDER BY 1, 2", (case_set,)))


def transform(features):
    """Log scale for skewed amounts, so a doubling counts the same for cheap and dear orders."""
    out = features.copy()
    for c in ("total_price", "total_freight", "weight_g", "freight_per_kg", "item_count", "installments"):
        out[c] = np.log1p(features[c])
    for c in ("freight_ratio", "price_vs_category"):
        out[c] = np.log(features[c] + 0.01)
    out["payment_gap"] = np.sign(features["payment_gap"]) * np.log1p(features["payment_gap"].abs())
    return out


class Baseline:
    """Category medians and feature scaling, learned from the fit period only."""

    def __init__(self, orders, items):
        self.category = items.groupby("category")["price"].median()
        self.overall = items["price"].median()  # for an unknown or new category
        logs = transform(self.features(orders, items))
        self.centre = logs.median()
        spread = (logs.quantile(0.75) - logs.quantile(0.25)) / 1.349
        self.spread = spread.where(spread > 0, logs.std()).where(lambda s: s > 0, 1.0)

    def features(self, orders, items):
        """One row per order. An unknown or zero weight leaves the weight features empty."""
        items = items.assign(weight_g=items["weight_g"].where(items["weight_g"] > 0),
                             usual=items["category"].map(self.category).fillna(self.overall))
        items = items.merge(orders[["case_id", "customer_state"]], on="case_id")
        items["same"] = items["seller_state"] == items["customer_state"]
        by = items.groupby("case_id")
        f = pd.DataFrame({"total_price": by["price"].sum(), "total_freight": by["freight"].sum(),
                          "weight_g": by["weight_g"].sum(min_count=1).where(by["weight_g"].count() == by.size()),
                          "item_count": by.size(), "same_state": by["same"].all().astype(float),
                          "usual": by["usual"].sum()})
        o = orders.set_index("case_id")
        f["installments"] = o["installments"]
        f["payment_gap"] = (o["total_payment"] - f["total_price"] - f["total_freight"]).round(2)
        f["freight_ratio"] = f["total_freight"] / f["total_price"].where(f["total_price"] > 0)
        f["freight_per_kg"] = f["total_freight"] / (f["weight_g"] / 1000)
        f["price_vs_category"] = f["total_price"] / f["usual"]
        return f[FEATURES].astype(float)

    def scale(self, features):
        """Distance from the 2017 median, in robust spreads. Missing values stay empty."""
        return (transform(features) - self.centre) / self.spread
