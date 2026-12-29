"""Read-only checks of the saved results. First run:
python pipeline.py 2024-01-01 2024-04-30"""
from datetime import date, timedelta

import pandas as pd
import psycopg2
import pytest


@pytest.fixture(scope="module")
def saved():
    conn = psycopg2.connect("", options="-c default_transaction_read_only=on")
    yield conn.cursor()
    conn.close()


def test_every_date_once(saved):
    saved.execute("SELECT run_date FROM daily_summary WHERE scenario_id = 'clean' AND run_date "
                  "BETWEEN '2024-01-01' AND '2024-04-30' ORDER BY 1")
    assert [r[0] for r in saved.fetchall()] == [date(2024, 1, 1) + timedelta(i) for i in range(121)]


@pytest.mark.parametrize("month", ["2024-01", "2024-02", "2024-03", "2024-04"])
def test_month_matches_pandas(saved, month):
    saved.execute("""SELECT sum(raw_rows), sum(raw_duplicates), sum(raw_fare_not_positive),
        sum(raw_distance_not_positive), sum(raw_distance_over_max),
        sum(raw_dropoff_not_after_pickup), sum(clean_rows)
        FROM daily_summary WHERE scenario_id = 'clean' AND to_char(run_date, 'YYYY-MM') = %s""", (month,))
    spark = [int(v) for v in saved.fetchone()]

    df = pd.read_parquet(f"/data/raw/yellow_tripdata_{month}.parquet")
    df["store_and_fwd_flag"] = df.store_and_fwd_flag.astype("category")  # saves memory
    raw = df[df.tpep_pickup_datetime.dt.strftime("%Y-%m") == month]
    copies = raw.duplicated()
    good_fare = raw.fare_amount > 0
    far_enough = raw.trip_distance > 0
    too_far = raw.trip_distance > 200
    good_time = raw.tpep_dropoff_datetime > raw.tpep_pickup_datetime
    clean = ~copies & good_fare & far_enough & ~too_far & good_time
    pandas = [int(v) for v in (len(raw), copies.sum(), (~good_fare).sum(), (~far_enough).sum(),
                               too_far.sum(), (~good_time).sum(), clean.sum())]
    assert spark == pandas
