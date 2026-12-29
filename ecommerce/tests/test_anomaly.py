"""The anomaly experiment on small made-up data. No saved results are used."""

import numpy as np
import pandas as pd
import pytest

import compare
import detectors
import faults
import features
import load


def made_up(n=300, seed=0):
    rng = np.random.default_rng(seed)
    ids = [f"o{i:04}" for i in range(n)]
    items = pd.DataFrame({"case_id": ids, "item": 1, "price": rng.lognormal(4, 1, n).round(2) + 1,
                          "freight": rng.lognormal(3, 0.4, n).round(2) + 1, "weight_g": rng.lognormal(6, 1, n).round() + 1,
                          "category": rng.choice(["a", "b"], n), "seller_state": rng.choice(["SP", "RJ"], n)})
    orders = pd.DataFrame({"case_id": ids, "customer_state": rng.choice(["SP", "RJ"], n),
                           "total_payment": (items["price"] + items["freight"]).round(2), "installments": rng.integers(1, 6, n)})
    return orders, items


def test_features_have_the_known_answers():
    fit_items = pd.DataFrame([("a", 1, 10.0, 1, 500, "toys", "SP"), ("b", 1, 30.0, 1, 500, "toys", "SP"),
                              ("c", 1, 100.0, 1, 500, "art", "SP")], columns=features.ITEM_COLUMNS)
    fit_orders = pd.DataFrame([("a", "SP", 11.0, 1), ("b", "SP", 31.0, 1), ("c", "SP", 101.0, 1)], columns=features.ORDER_COLUMNS)
    baseline = features.Baseline(fit_orders, fit_items)  # medians: toys 20, art 100, overall 30
    items = pd.DataFrame([("x", 1, 60.0, 5.0, 1500, "toys", "SP"), ("x", 2, 20.0, 15.0, 500, "new", "RJ"),
                          ("y", 1, 50.0, 10.0, None, None, "SP"), ("z", 1, 50.0, 0.0, 0, "art", "SP")], columns=features.ITEM_COLUMNS)
    orders = pd.DataFrame([("x", "SP", 103.5, 3), ("y", "SP", 60.0, 1), ("z", "RJ", 49.0, 1)], columns=features.ORDER_COLUMNS)
    f = baseline.features(orders, items)
    assert f.loc["x"].to_dict() == {
        "total_price": 80, "total_freight": 20, "freight_ratio": 0.25, "weight_g": 2000, "freight_per_kg": 10,
        "item_count": 2, "installments": 3, "payment_gap": 3.5, "same_state": 0, "price_vs_category": 80 / 50}
    assert f.loc["y", "same_state"] == 1 and f.loc["y", "price_vs_category"] == 50 / 30
    assert f.loc[["y", "z"], ["weight_g", "freight_per_kg"]].isna().all(axis=None)  # unknown and zero weight
    assert f.loc["z", "payment_gap"] == -1
    assert np.isfinite(detectors.forest_input(f, baseline)).all()
    fired = detectors.rule_deviations(f, baseline)
    weight_rules = [k for k, (name, _) in enumerate(detectors.RULES) if name in ("weight_g", "freight_per_kg")]
    assert np.isfinite(fired).all() and (fired[1:, weight_rules] == 0).all()


@pytest.mark.parametrize("fault", faults.FAULTS)
@pytest.mark.parametrize("severity", faults.SEVERITIES)
def test_each_fault_does_what_it_says(fault, severity):
    orders, items = made_up()
    normal = items.groupby("case_id")[["freight", "weight_g"]].sum()
    order, item = orders.set_index("case_id").loc["o0007"], items[items["case_id"] == "o0007"]
    kept = order.copy(), item.copy()
    new_order, new_item = faults.inject(order, item, fault, severity, np.random.default_rng(1), normal)
    pd.testing.assert_series_equal(order, kept[0])  # the original is untouched
    pd.testing.assert_frame_equal(item, kept[1])
    changed = {c for c in ("price", "freight", "weight_g") if new_item[c].iloc[0] != item[c].iloc[0]}
    assert changed == {"freight_high": {"freight"}, "price_wrong": {"price"}, "weight_unit": {"weight_g"},
                       "payment_mismatch": set(), "freight_weight_misfit": {"freight", "weight_g"}}[fault]
    gap = round(new_order["total_payment"] - new_item["price"].sum() - new_item["freight"].sum(), 2)
    assert (gap != 0) == (fault == "payment_mismatch")
    if fault == "freight_high":
        assert new_item["freight"].iloc[0] == pytest.approx(item["freight"].iloc[0] * faults.FACTOR[fault][severity - 1], abs=0.01)
    if fault == "freight_weight_misfit":  # each value alone is ordinary
        for c in ("freight", "weight_g"):
            assert normal[c].quantile(0.05) < new_item[c].iloc[0] < normal[c].quantile(0.95)


def test_sets_are_repeatable_and_case_numbers_do_not_give_faults_away():
    orders, items = made_up(400)
    normal = items.groupby("case_id")[["freight", "weight_g"]].sum()
    first, again = (faults.make_set(orders, items, normal, 5, 5) for _ in range(2))
    for a, b in zip(first, again):
        pd.testing.assert_frame_equal(a, b)
    other = faults.make_set(orders, items, normal, 6, 5)
    truth = first[2]
    assert set(truth.loc[truth["fault"] != "clean", "order_id"]) != set(other[2].loc[other[2]["fault"] != "clean", "order_id"])
    assert (truth["fault"] == "clean").sum() == 400 and len(truth) == 500
    assert truth[truth["fault"] != "clean"].groupby(["fault", "severity"]).size().eq(5).all()
    assert 150 < truth.loc[truth["fault"] != "clean", "case_id"].mean() < 350  # mixed in, not at the end
    assert set(first[0].columns) == set(features.ORDER_COLUMNS) and set(first[1].columns) == set(features.ITEM_COLUMNS)
    assert faults.SETS["tuning"][0] != faults.SETS["test"][0]
    # A clean case still has its original values.
    clean = truth[truth["fault"] == "clean"].merge(first[0], on="case_id").merge(orders, left_on="order_id", right_on="case_id")
    assert (clean["total_payment_x"] == clean["total_payment_y"]).all()


def fill(conn, orders, items, year):
    """Save made-up orders as loaded tables, bought in the given year."""
    with conn, conn.cursor() as cur:
        for (_, o), (_, i) in zip(orders.iterrows(), items.iterrows()):
            key = f"{year}{o['case_id']}"
            cur.execute("INSERT INTO customers VALUES (%s, 'u', '1', 'x', %s)", (key, o["customer_state"]))
            cur.execute("INSERT INTO sellers VALUES (%s, '1', 'x', %s)", (key, i["seller_state"]))
            cur.execute("INSERT INTO products (product_id, product_category_name, product_weight_g) VALUES (%s, %s, %s)",
                        (key, i["category"], i["weight_g"]))
            cur.execute("INSERT INTO order_items VALUES (%s, 1, %s, %s, NULL, %s, %s)", (key, key, key, i["price"], i["freight"]))
            cur.execute("INSERT INTO payments VALUES (%s, 1, 'boleto', %s, %s)", (key, int(o["installments"]), o["total_payment"]))
            cur.execute("""INSERT INTO order_summary (order_id, split, customer_id, item_count, total_price, total_freight,
                total_payment, payment_type_count, purchased_at) VALUES (%s, 'development', %s, 1, %s, %s, %s, 1, %s)""",
                        (key, key, i["price"], i["freight"], o["total_payment"], f"{year}-02-01"))


def saved_scores(conn):
    rows = features.select(conn, "SELECT case_id, rules, ml FROM anomaly_scores ORDER BY 1")
    return np.column_stack([np.array(rows["rules"].tolist()), np.array(rows["ml"].tolist())])


def test_scores_never_use_later_orders_and_are_repeatable(schema, capsys):
    conn = load.connect()
    fill(conn, *made_up(120), 2017)
    orders, items = made_up(80, seed=1)
    fill(conn, orders, items, 2018)
    assert len(features.load_period(conn, "fit")[0]) == 120 and len(features.load_period(conn, "tuning")[0]) == 80
    normal = items.groupby("case_id")[["freight", "weight_g"]].sum()
    faults.save(conn, "tuning", *faults.make_set(orders, items, normal, 1, 1)[:2])
    configs = detectors.FORESTS[:2]
    detectors.score(conn, "tuning", configs)
    before = saved_scores(conn)
    detectors.score(conn, "tuning", configs)
    np.testing.assert_array_equal(saved_scores(conn), before)
    with conn, conn.cursor() as cur:  # wreck every order bought after 2017
        cur.execute("UPDATE order_items SET price = price * 1000, freight_value = 0 WHERE order_id LIKE '2018%'")
        cur.execute("UPDATE order_summary SET total_payment = 1 WHERE order_id LIKE '2018%'")
        cur.execute("UPDATE products SET product_weight_g = 1, product_category_name = 'z' WHERE product_id LIKE '2018%'")
    detectors.score(conn, "tuning", configs)
    np.testing.assert_array_equal(saved_scores(conn), before)
    conn.close()


def test_search_matches_trying_everything_and_respects_the_budget():
    rng = np.random.default_rng(3)
    deviations = np.zeros((400, len(detectors.RULES)))
    deviations[:, :3] = rng.exponential(1, (400, 3))
    clean = np.ones(400, dtype=bool)
    clean[:40] = False
    deviations[:20, 0] += 3
    deviations[20:40, 2] += 2
    limits = [[1, 2, 3, 4, compare.OFF]] * 3 + [[5, compare.OFF]] * (len(detectors.RULES) - 3)
    budget, best = 12, (-1, 0)
    for a in limits[0]:
        for b in limits[1]:
            for c in limits[2]:
                flagged = (deviations[:, 0] > a) | (deviations[:, 1] > b) | (deviations[:, 2] > c)
                if (flagged & clean).sum() <= budget:
                    best = max(best, (int((flagged & ~clean).sum()), -int((flagged & clean).sum())))
    found = compare.search(deviations, limits, clean, budget)
    assert found[:2] == best
    flagged = compare.rule_score(deviations, found[3]) > 1
    assert (flagged & clean).sum() == -found[1] <= budget and (flagged & ~clean).sum() == found[0]


def test_ml_threshold_respects_the_budget():
    scores, clean = np.arange(1000.0), np.arange(1000) % 2 == 0
    t = compare.ml_threshold(scores, clean, 5)
    assert ((scores > t) & clean).sum() == 5


def test_metrics_have_the_known_answers():
    n = len(detectors.RULES)
    deviations = np.zeros((6, n))
    deviations[[0, 1, 4], 0] = 2.0
    ml = np.column_stack([[0.9, 0.1, 0.9, 0.1, 0.1, 0.1]] * 2)
    truth = pd.DataFrame({"fault": ["price_wrong"] * 2 + ["weight_unit"] * 2 + ["clean"] * 2, "severity": [1, 2, 3, 4, 0, 0]})
    limits = [1.0] + [compare.OFF] * (n - 1)
    settings = {"rules": {"limits": limits}, "ml": {"threshold": 0.5}, "rules + ml": {"limits": limits, "threshold": 0.5}}
    r, _ = compare.summarise(deviations, ml, truth, settings, days=2)
    assert [(r["methods"][m]["caught"], r["methods"][m]["clean_flagged"]) for m in compare.METHODS] == [(2, 1), (2, 0), (3, 1)]
    assert r["methods"]["rules"]["precision"] == 2 / 3 and r["methods"]["rules"]["clean_flagged_per_day"] == 0.5
    assert r["overlap"]["both"] == 1 and r["overlap"]["neither"] == 1
    assert r["overlap"]["ml_only"] == [{"fault": "weight_unit", "severity": 3, "n": 1}]
    assert r["overlap"]["rules_only"] == [{"fault": "price_wrong", "severity": 2, "n": 1}]
