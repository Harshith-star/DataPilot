"""Mix faulty copies of orders into a set: python faults.py tuning|test

Copies only: the loaded tables are not changed. The labels go to LABEL_DIR,
which only compare.py reads. The database gets shuffled case numbers.
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from psycopg2.extras import execute_values

import features
import load

LABEL_DIR = "/data/olist_evaluation"
SETS = {"tuning": (101, 10), "test": (202, 20)}  # name: (seed, faults per type and severity)
FAULTS = ("freight_high", "price_wrong", "weight_unit", "payment_mismatch", "freight_weight_misfit")
SEVERITIES = (1, 2, 3, 4)  # subtle to obvious
FACTOR = {
    "freight_high": (1.5, 2.5, 5, 10),
    "price_wrong": (1.5, 3, 10, 100),          # up or down
    "weight_unit": (2.205, 10, 100, 1000),     # up or down: pounds for kilograms, then lost zeros
    "payment_mismatch": (0.01, 0.05, 0.25, 0.75),  # share of the payment added or lost
}
# Freight and weight both stay inside this range of 2017 orders, at opposite ends.
MISFIT_SHARE = (0.35, 0.25, 0.15, 0.07)


def money(values):
    return values.round(2).clip(lower=0.01)


def inject(order, items, fault, severity, rng, normal):
    """Return a faulty copy (order, items). normal: 2017 totals of freight and weight."""
    order, items = order.copy(), items.copy()
    before = items["price"].sum() + items["freight"].sum()
    up = rng.random() < 0.5
    if fault == "freight_weight_misfit":
        low, high = MISFIT_SHARE[severity - 1], 1 - MISFIT_SHARE[severity - 1]
        for column, share in (("freight", high if up else low), ("weight_g", low if up else high)):
            items[column] *= normal[column].quantile(share) / items[column].sum()
        items["freight"] = money(items["freight"])
    else:
        size = FACTOR[fault][severity - 1]
        factor = size if up else 1 / size
        if fault == "freight_high":
            items["freight"] = money(items["freight"] * size)
        elif fault == "price_wrong":
            items["price"] = money(items["price"] * factor)
        elif fault == "weight_unit":
            items["weight_g"] *= factor
        elif fault == "payment_mismatch":
            change = max(round(order["total_payment"] * size, 2), 0.02)
            order["total_payment"] = round(order["total_payment"] + (change if up else -change), 2)
            return order, items
        else:
            raise ValueError(fault)
    # The payment follows the new price and freight, so only the fault itself can give it away.
    order["total_payment"] = round(order["total_payment"] + items["price"].sum() + items["freight"].sum() - before, 2)
    return order, items


def make_set(orders, items, normal, seed, per_cell):
    """(orders, items, labels) for the real orders plus the faulty copies, under shuffled case numbers."""
    rng = np.random.default_rng(seed)
    totals = items.groupby("case_id").agg(freight=("freight", "sum"), least=("weight_g", "min"),
                                          known=("weight_g", "count"), n=("weight_g", "size"))
    usable = totals.index[(totals["freight"] > 0) & (totals["least"] > 0) & (totals["known"] == totals["n"])]
    plan = [(f, s) for f in FAULTS for s in SEVERITIES for _ in range(per_cell)]
    sources = rng.choice(np.sort(usable), size=len(plan), replace=False)
    by_order = orders.set_index("case_id")
    by_items = dict(list(items[items["case_id"].isin(sources)].groupby("case_id")))
    new_orders, new_items, labels = [orders], [items], []
    for i, (source, (fault, severity)) in enumerate(zip(sources, plan)):
        order, changed = inject(by_order.loc[source], by_items[source], fault, severity, rng, normal)
        key = f"copy-{i}"
        new_orders.append(pd.DataFrame([{"case_id": key, **order}]))
        new_items.append(changed.assign(case_id=key))
        labels.append((key, source, fault, severity))
    all_orders, all_items = pd.concat(new_orders, ignore_index=True), pd.concat(new_items, ignore_index=True)
    numbers = pd.Series(rng.permutation(len(all_orders)) + 1, index=all_orders["case_id"])
    known = pd.DataFrame(labels, columns=["key", "order_id", "fault", "severity"]).set_index("key")
    truth = pd.DataFrame({"case_id": numbers, "order_id": known["order_id"].reindex(numbers.index)})
    truth["order_id"] = truth["order_id"].fillna(truth.index.to_series())
    truth["fault"] = known["fault"].reindex(numbers.index).fillna("clean")
    truth["severity"] = known["severity"].reindex(numbers.index).fillna(0).astype(int)
    for frame in (all_orders, all_items):
        frame["case_id"] = frame["case_id"].map(numbers)
    return (all_orders.sort_values("case_id")[features.ORDER_COLUMNS],
            all_items.sort_values(["case_id", "item"])[features.ITEM_COLUMNS],
            truth.reset_index(drop=True).sort_values("case_id", ignore_index=True))


def save(conn, name, orders, items):
    with conn, conn.cursor() as cur:
        for table, frame in (("anomaly_orders", orders), ("anomaly_items", items)):
            cur.execute(f"DELETE FROM {table} WHERE case_set = %s", (name,))
            rows = frame.astype(object).where(frame.notna(), None).itertuples(index=False, name=None)
            execute_values(cur, f"INSERT INTO {table} (case_set, {', '.join(frame.columns)}) VALUES %s",
                           [(name, *r) for r in rows], page_size=1000)
        cur.execute("DELETE FROM anomaly_scores WHERE case_set = %s", (name,))


if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in SETS:
        sys.exit(__doc__)
    name = sys.argv[1]
    if Path(LABEL_DIR, "report_test.json").exists():
        sys.exit("The test has already been run, so the sets are frozen.")
    conn = load.connect()
    fit_items = features.load_period(conn, "fit")[1].groupby("case_id")[["freight", "weight_g"]].sum(min_count=1)
    seed, per_cell = SETS[name]
    orders, items, truth = make_set(*features.load_period(conn, name), fit_items, seed, per_cell)
    save(conn, name, orders, items)
    truth.to_csv(Path(LABEL_DIR, f"labels_{name}.csv"), index=False)
    print(f"{name}: {len(orders):,} cases, {(truth['fault'] != 'clean').sum()} of them faulty copies")
