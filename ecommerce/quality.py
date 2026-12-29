"""Check the loaded data and save the results: python quality.py

Only orders bought in the development period are checked, with the items,
payments, customers, products and sellers they use. There is deliberately no
option for the test period.
"""
import load

KEYS = {table: key for table, (_, _, key) in load.TABLES.items()}
SCOPE = {  # the development rows of each table
    "orders": "SELECT * FROM orders WHERE order_id IN (SELECT order_id FROM dev)",
    "order_items": "SELECT * FROM order_items WHERE order_id IN (SELECT order_id FROM dev)",
    "payments": "SELECT * FROM payments WHERE order_id IN (SELECT order_id FROM dev)",
    "customers": "SELECT * FROM customers WHERE customer_id IN (SELECT customer_id FROM dev)",
    "products": "SELECT * FROM products WHERE product_id IN (SELECT product_id FROM dev_order_items)",
    "sellers": "SELECT * FROM sellers WHERE seller_id IN (SELECT seller_id FROM dev_order_items)",
}
CLOSED_EARLY = "('canceled', 'unavailable')"  # may have no items, approval or payment
APPROVED = "('approved', 'invoiced', 'processing', 'shipped', 'delivered')"
SENT = "('shipped', 'delivered')"
LATER_DATES = {  # column: statuses that must have it
    "order_approved_at": APPROVED, "order_delivered_carrier_date": SENT,
    "order_delivered_customer_date": "('delivered')"}
NOT_NEGATIVE = {
    "order_items": ("price", "freight_value"), "payments": ("payment_value", "payment_installments"),
    "products": ("product_weight_g", "product_length_cm", "product_height_cm", "product_width_cm",
                 "product_photos_qty", "product_name_lenght", "product_description_lenght")}
DATE_ORDER = (  # (later, earlier, description)
    ("order_approved_at", "order_purchase_timestamp", "approved before purchase"),
    ("order_delivered_carrier_date", "order_purchase_timestamp", "handed to carrier before purchase"),
    ("order_delivered_carrier_date", "order_approved_at", "handed to carrier before approval"),
    ("order_delivered_customer_date", "order_purchase_timestamp", "delivered before purchase"),
    ("order_delivered_customer_date", "order_delivered_carrier_date", "delivered before handed to carrier"),
    ("order_estimated_delivery_date", "order_purchase_timestamp", "estimated delivery before purchase"),
)


def columns(table):
    return [c.split()[0] for c in load.TABLES[table][1].replace(load.MONEY, "decimal").split(",")]


def checks():
    """[(area, name, kind, table, bad, applies)]: rows where `applies` are checked, and `bad` ones counted."""
    out = []

    def add(area, name, table, bad, applies="true", kind="fault"):
        out.append((area, name, kind, table, bad, applies))

    def missing(table, column, parent):
        add("links", f"{table}: {column} not in {parent}", table,
            f"NOT EXISTS (SELECT 1 FROM {parent} p WHERE p.{column} = t.{column})", f"{column} IS NOT NULL")

    missing("orders", "customer_id", "customers")
    missing("order_items", "product_id", "products")
    missing("order_items", "seller_id", "sellers")
    for child in ("order_items", "payments"):  # no order means no date, so these belong to no period
        add("links", f"{child}: order_id not in orders (whole file, no date)", f"all {child}",
            "NOT EXISTS (SELECT 1 FROM orders p WHERE p.order_id = t.order_id)")
    for child in ("order_items", "payments"):
        none = f"NOT EXISTS (SELECT 1 FROM {child} c WHERE c.order_id = t.order_id)"
        noun = "items" if child == "order_items" else "payments"
        other = f"order_status NOT IN {CLOSED_EARLY}"
        if child == "order_items":  # the order may simply not be finished
            add("links", "orders with no items, created", "orders", none, "order_status = 'created'", "info")
            other += " AND order_status <> 'created'"
        add("links", f"orders with no {noun}, other statuses", "orders", none, other)
        add("links", f"orders with no {noun}, canceled or unavailable", "orders", none,
            f"order_status IN {CLOSED_EARLY}", "info")
    for table, key in KEYS.items():
        same = " AND ".join(f"d.{c} = t.{c}" for c in key)
        add("duplicates", f"{table}: extra rows with the same {' + '.join(key)}", table,
            f"EXISTS (SELECT 1 FROM {table} d WHERE {same} AND d.ctid < t.ctid)")
    for table in load.TABLES:
        for column in columns(table):
            if column in LATER_DATES:
                needed = f"order_status IN {LATER_DATES[column]}"
                add("nulls", f"orders: {column}, status says it happened", table, f"{column} IS NULL", needed)
                add("nulls", f"orders: {column}, not expected yet", table, f"{column} IS NULL",
                    f"order_status NOT IN {LATER_DATES[column]}", "info")
            else:
                add("nulls", f"{table}: {column}", table, f"{column} IS NULL")
    for table, names in NOT_NEGATIVE.items():
        for column in names:
            add("negative", f"{table}: {column} below 0", table, f"{column} < 0", f"{column} IS NOT NULL")
    for later, earlier, name in DATE_ORDER:
        # Approval may only have been recorded late, so this one is not counted as a fault.
        kind = "info" if name == "handed to carrier before approval" else "fault"
        add("dates", name, "orders", f"{later} < {earlier}", f"{later} IS NOT NULL AND {earlier} IS NOT NULL", kind)
    both = "item_count > 0 AND total_payment IS NOT NULL"
    add("payments", "payment differs from price + freight by more than 0.01", "summary",
        "abs(total_payment - total_price - total_freight) > 0.01", both)
    return out


def run(conn):
    """Run every check, save the results and return them."""
    results = []
    with conn, conn.cursor() as cur:
        cur.execute("CREATE TEMP TABLE dev ON COMMIT DROP AS SELECT * FROM order_summary WHERE split = 'development'")
        for table, rows in SCOPE.items():
            cur.execute(f"CREATE TEMP TABLE dev_{table} ON COMMIT DROP AS {rows}")
            cur.execute(f"CREATE INDEX ON dev_{table} ({', '.join(KEYS[table])})")  # duplicate look-ups
            cur.execute(f"ANALYZE dev_{table}")
        for area, name, kind, table, bad, applies in checks():
            source = {"summary": "dev"}.get(table, table[4:] if table.startswith("all ") else f"dev_{table}")
            if area == "duplicates":  # look for the twin among the development rows
                bad = bad.replace(f"FROM {table} d", f"FROM dev_{table} d")
            cur.execute(f"SELECT count(*) FILTER (WHERE {bad}), count(*) FROM {source} t WHERE {applies}")
            results.append((len(results) + 1, area, name, kind, *cur.fetchone()))
        cur.execute("DELETE FROM quality_results")
        cur.executemany("INSERT INTO quality_results VALUES (%s, %s, %s, %s, %s, %s)", results)
    return results


if __name__ == "__main__":
    print("Development period only: orders bought January 2017 to April 2018")
    found = run(load.connect())
    for title, kind in (("Faults", "fault"), ("Information only, not faults", "info")):
        print(f"\n{title}")
        for _, area, name, k, bad, checked in found:
            if k == kind and (bad or area not in ("nulls", "negative")):
                share = f"{100 * bad / checked:.2f}%" if checked else "-"
                print(f"  {area:10} {name:75} {bad:>7,} of {checked:>8,}  {share:>7}")
    clean = {area: sum(1 for r in found if r[1] == area and r[3] == "fault" and not r[4]) for area in ("nulls", "negative")}
    print(f"\nNothing found in {clean['nulls']} other null checks and {clean['negative']} negative-value checks.")
