from datetime import date

import pandas as pd
import pytest

import pipeline

DAY = date(2024, 1, 10)


def test_spark_matches_pandas(db):
    pipeline.run(DAY)
    db.execute("SELECT raw_rows, raw_duplicates, clean_rows, raw_null_pct, clean_mean_fare, "
               "clean_mean_distance, raw_mean_fare, raw_median_fare, raw_mean_distance, "
               "raw_median_distance "
               "FROM daily_summary WHERE run_date = %s", (DAY,))
    spark = db.fetchone()

    # Separate calculation straight from the raw file, using no pipeline code.
    df = pd.read_parquet("/data/raw/yellow_tripdata_2024-01.parquet")
    raw = df[df.tpep_pickup_datetime.dt.date == DAY]
    good = raw.drop_duplicates().query(
        "fare_amount > 0 and 0 < trip_distance <= 200 "
        "and tpep_dropoff_datetime > tpep_pickup_datetime")
    expected = (len(raw), int(raw.duplicated().sum()), len(good),
                raw.isna().to_numpy().mean() * 100, good.fare_amount.mean(),
                good.trip_distance.mean(), raw.fare_amount.mean(), raw.fare_amount.median(),
                raw.trip_distance.mean(), raw.trip_distance.median())
    print("\nspark ", spark, "\npandas", expected)

    assert len(good) > 0
    assert spark[:3] == expected[:3]
    assert spark == pytest.approx(expected, rel=1e-9)
