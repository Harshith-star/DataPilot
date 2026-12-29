"""Load the Olist files and build one row per order: python load.py

Raw files are only read. Each run replaces the tables in one transaction, so a
re-run adds nothing and a failed run changes nothing. All tables are in the
PostgreSQL schema "olist".
"""
import csv
import io
import os
import time
from pathlib import Path

import psycopg2
from pyspark.sql import SparkSession, Window, functions as F

RAW_DIR = "/data/olist"
MONEY = "decimal(10,2)"
TABLES = {  # table: (file, columns with explicit types, key)
    "orders": ("olist_orders_dataset.csv", """order_id string, customer_id string, order_status string,
        order_purchase_timestamp timestamp_ntz, order_approved_at timestamp_ntz,
        order_delivered_carrier_date timestamp_ntz, order_delivered_customer_date timestamp_ntz,
        order_estimated_delivery_date timestamp_ntz""", ["order_id"]),
    "order_items": ("olist_order_items_dataset.csv", f"""order_id string, order_item_id int, product_id string,
        seller_id string, shipping_limit_date timestamp_ntz, price {MONEY}, freight_value {MONEY}""",
                    ["order_id", "order_item_id"]),
    "payments": ("olist_order_payments_dataset.csv", f"""order_id string, payment_sequential int,
        payment_type string, payment_installments int, payment_value {MONEY}""",
                 ["order_id", "payment_sequential"]),
    "customers": ("olist_customers_dataset.csv", """customer_id string, customer_unique_id string,
        customer_zip_code_prefix string, customer_city string, customer_state string""", ["customer_id"]),
    "products": ("olist_products_dataset.csv", """product_id string, product_category_name string,
        product_name_lenght int, product_description_lenght int, product_photos_qty int, product_weight_g int,
        product_length_cm int, product_height_cm int, product_width_cm int""", ["product_id"]),
    "sellers": ("olist_sellers_dataset.csv", """seller_id string, seller_zip_code_prefix string,
        seller_city string, seller_state string""", ["seller_id"]),
}
SPLITS = (  # (name, first purchase day, first day after)
    ("development", "2017-01-01", "2018-05-01"),
    ("test", "2018-05-01", "2018-09-01"),
)  # any other order is "excluded"


def get_spark():
    spark = (SparkSession.builder.master("local[4]").appName("olist")
             .config("spark.driver.memory", "1g").config("spark.sql.shuffle.partitions", "4")
             .config("spark.ui.enabled", "false").getOrCreate())
    spark.sparkContext.setLogLevel("ERROR")
    return spark


def read(spark, table, folder=RAW_DIR):
    """FAILFAST: a value that does not fit its type stops the load instead of becoming null."""
    file, columns, _ = TABLES[table]
    return (spark.read.option("timestampNTZFormat", "yyyy-MM-dd HH:mm:ss")
            .csv(f"{folder}/{file}", schema=columns, header=True, enforceSchema=False, mode="FAILFAST", escape='"'))


def one_per_key(df, key):
    """Keep one row per key, always the same one, so a duplicate key cannot multiply a join."""
    order = Window.partitionBy(*key).orderBy(*[F.col(c).asc_nulls_last() for c in df.columns])
    return df.withColumn("_n", F.row_number().over(order)).where("_n = 1").drop("_n")


def split_of(purchased):
    chosen = F.lit("excluded")
    for name, first, after in SPLITS:
        inside = (purchased >= F.lit(first).cast("timestamp_ntz")) & (purchased < F.lit(after).cast("timestamp_ntz"))
        chosen = F.when(inside, name).otherwise(chosen)
    return chosen


def summarise(tables):
    """One row per order. Items and payments are each added up per order BEFORE joining."""
    t = {name: one_per_key(tables[name], TABLES[name][2]) for name in ("orders", "order_items", "payments", "products")}
    items = (t["order_items"].join(t["products"].select("product_id", "product_weight_g"), "product_id", "left")
             .groupBy("order_id").agg(
                 F.count("*").cast("int").alias("item_count"), F.sum("price").alias("total_price"),
                 F.sum("freight_value").alias("total_freight"),
                 F.when(F.count("product_weight_g") == F.count("*"), F.sum("product_weight_g")).alias("product_weight_g")))
    by_type = t["payments"].groupBy("order_id", "payment_type").agg(F.sum("payment_value").alias("paid"))
    payments = by_type.groupBy("order_id").agg(
        F.sum("paid").alias("total_payment"), F.count("*").cast("int").alias("payment_type_count"),
        # Largest amount first; the name settles a tie.
        F.min(F.struct((-F.col("paid")).alias("minus_paid"), "payment_type"))["payment_type"].alias("payment_type"))
    return (t["orders"].where("order_id IS NOT NULL").join(items, "order_id", "left").join(payments, "order_id", "left").select(
        "order_id", split_of(F.col("order_purchase_timestamp")).alias("split"), "customer_id",
        F.col("order_status").alias("status"), F.coalesce("item_count", F.lit(0)).alias("item_count"),
        "total_price", "total_freight", "total_payment", "payment_type",
        F.coalesce("payment_type_count", F.lit(0)).alias("payment_type_count"), "product_weight_g",
        F.col("order_purchase_timestamp").alias("purchased_at"), F.col("order_approved_at").alias("approved_at"),
        F.col("order_delivered_carrier_date").alias("handed_to_carrier_at"),
        F.col("order_delivered_customer_date").alias("delivered_at"),
        F.col("order_estimated_delivery_date").alias("estimated_delivery_at")))


def connect():
    """Connect with the olist schema as the only search path, so no other table can be touched."""
    schema = os.environ.get("OLIST_SCHEMA", "olist")
    conn = psycopg2.connect("", options=f"-c search_path={schema}")
    with conn, conn.cursor() as cur:
        cur.execute(f"CREATE SCHEMA IF NOT EXISTS {schema}")
        cur.execute(Path(__file__).with_name("schema.sql").read_text())
    return conn


def replace(cur, table, df):
    """Replace a table's rows inside the caller's transaction. Returns the number of rows."""
    text, rows = io.StringIO(), df.collect()
    csv.writer(text).writerows(rows)  # None is written as an empty field, which COPY reads as null
    text.seek(0)
    cur.execute(f"DELETE FROM {table}")
    cur.copy_expert(f"COPY {table} ({', '.join(df.columns)}) FROM STDIN WITH (FORMAT csv)", text)
    return len(rows)


def load(folder=RAW_DIR):
    """Load all six files and rebuild order_summary. Returns {table: rows}."""
    spark = get_spark()
    tables = {name: read(spark, name, folder).cache() for name in TABLES}
    conn = connect()
    try:
        with conn, conn.cursor() as cur:
            counts = {name: replace(cur, name, df) for name, df in tables.items()}
            counts["order_summary"] = replace(cur, "order_summary", summarise(tables))
            cur.execute("DELETE FROM quality_results")  # they described the previous load
        return counts
    finally:
        conn.close()
        for df in tables.values():
            df.unpersist()


if __name__ == "__main__":
    started = time.monotonic()
    for table, rows in load().items():
        print(f"{table:14} {rows:>8,} rows")
    print(f"done in {time.monotonic() - started:.1f}s")
