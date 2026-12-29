"""The rolling baseline and each rule, against a made-up history."""
import copy
import math
from datetime import date, timedelta

import pytest

import detect

TYPES = {"fare_amount": "double", "trip_distance": "double", "Airport_fee": "double"}
SETTINGS = {"spreads": 3, "null_rise": 1.0, "minimum": {
    "raw_rows": 15, "null_pct": 1, "raw_invalid_pct": 1, "raw_mean_fare": 5, "raw_median_fare": 5,
    "raw_mean_distance": 10, "raw_median_distance": 5}}


def day_metrics(day):
    wobble = day.toordinal() % 3 - 1  # -1, 0 or 1
    weekend = day.weekday() >= 5
    return {
        "scenario_id": "clean", "run_date": day,
        "raw_rows": (60_000 if weekend else 100_000) + 500 * wobble,
        "raw_null_pct": 1 + 0.1 * wobble, "duplicate_pct": 0.0, "raw_invalid_pct": 3 + 0.1 * wobble,
        "raw_mean_fare": 18 + 0.1 * wobble, "raw_median_fare": 12.8,
        "raw_mean_distance": 3.5 + 0.05 * wobble, "raw_median_distance": 1.7,
        "types": dict(TYPES),
        "nulls": {"fare_amount": 0.0, "trip_distance": 0.0, "Airport_fee": 3 + 0.1 * wobble},
    }


@pytest.fixture
def clean():
    return [day_metrics(date(2024, 1, 1) + timedelta(days=i)) for i in range(121)]


def fired(run, clean):
    return {(m[0], m[1]) for m in detect.measure(run, clean) if detect.is_finding(m, SETTINGS)}


def monday():
    return day_metrics(date(2024, 3, 4))


def test_baseline_never_uses_the_same_or_a_future_day(clean):
    """For every day: wrecking it and all later days changes nothing it is judged by."""
    for run in clean:
        day = run["run_date"]
        assert all(r["run_date"] < day for r in detect.history(run, clean))
        wrecked = [r if r["run_date"] < day else
                   {**r, "raw_rows": 1, "raw_null_pct": 99.0, "duplicate_pct": 50.0,
                    "raw_invalid_pct": 99.0, "raw_mean_fare": 999.0, "raw_median_fare": 999.0,
                    "raw_mean_distance": 999.0, "raw_median_distance": 999.0, "types": {}, "nulls": {}}
                   for r in clean]
        assert detect.measure(run, wrecked) == detect.measure(run, clean)
        if detect.measure(run, clean) is not None:
            assert detect.features(run, wrecked) == detect.features(run, clean)


def test_earlier_days_do_change_the_baseline(clean):
    """Guards the test above: it would also pass if history were ignored."""
    run = monday()
    changed = [{**r, "raw_mean_fare": 30.0} if r["run_date"] < run["run_date"] else r for r in clean]
    assert detect.measure(run, changed) != detect.measure(run, clean)


def test_weekdays_and_weekends_are_kept_apart(clean):
    for run in clean:
        weekend = run["run_date"].weekday() >= 5
        past = detect.history(run, clean)
        assert all((r["run_date"].weekday() >= 5) == weekend for r in past)
        assert all(run["run_date"] - r["run_date"] <= timedelta(days=28) for r in past)


def test_minimum_history(clean):
    # 1-9 Jan 2024 starts on a Monday: 9 Jan is the first day with six earlier weekdays.
    judged = [r["run_date"] for r in clean if detect.measure(r, clean) is not None]
    assert judged[0] == date(2024, 1, 9)
    assert min(d for d in judged if d.weekday() >= 5) == date(2024, 1, 27)


def test_median_and_mad_by_hand():
    # median 10, absolute gaps 2 1 0 1 90 -> MAD 1
    assert detect.compare(15, [8, 9, 10, 11, 100], False) == (10, 5, pytest.approx(1.4826))
    assert detect.compare(15, [8, 9, 10, 11, 100], True) == (10, 50, pytest.approx(14.826))


def test_forest_is_fitted_only_on_days_before_april(clean):
    april = [r for r in clean if r["run_date"] > detect.TUNE_END]
    assert april
    before = [r for r in clean if r["run_date"] <= detect.TUNE_END]
    run = {**monday(), "raw_rows": 50_000}
    assert detect.Forest(clean).score(run) == detect.Forest(before).score(run)


def test_ordinary_days_are_not_flagged(clean):
    assert not any(fired(r, clean) for r in clean if detect.measure(r, clean) is not None)


def test_null_rule_names_the_column_and_scales_with_its_usual_level(clean):
    run = monday()
    run["nulls"]["fare_amount"] = 2.0  # usually 0
    assert fired(run, clean) == {("null_pct", "fare_amount")}
    run = monday()
    run["nulls"]["Airport_fee"] = 5.0  # usually 3: unusual, but less than double
    assert not fired(run, clean)
    run["nulls"]["Airport_fee"] = 7.0
    assert fired(run, clean) == {("null_pct", "Airport_fee")}


def test_duplicate_rule_is_fixed_whatever_the_history(clean):
    past_full_of_copies = [{**r, "duplicate_pct": 5.0} for r in clean]
    assert fired({**monday(), "duplicate_pct": 0.2}, past_full_of_copies) == {
        ("duplicates", "duplicate_pct")}
    assert not fired({**monday(), "duplicate_pct": 0.1}, clean)


def test_invalid_rule(clean):
    assert fired({**monday(), "raw_invalid_pct": 9.0}, clean) == {("invalid_pct", "raw_invalid_pct")}


def test_row_drop_is_judged_against_the_same_type_of_day(clean):
    assert fired({**monday(), "raw_rows": 60_000}, clean) == {("row_count_drop", "raw_rows")}
    assert not fired({**day_metrics(date(2024, 3, 9)), "raw_rows": 60_000}, clean)  # Saturday
    assert not fired({**monday(), "raw_rows": 200_000}, clean)  # a rise is not a drop
    assert not fired({**monday(), "raw_rows": 90_000}, clean)  # unusual, but below the minimum


@pytest.mark.parametrize("metric", detect.SHIFTS)
@pytest.mark.parametrize("factor", [0.5, 1.5])
def test_value_shift_both_directions(clean, metric, factor):
    run = monday()
    run[metric] *= factor
    assert fired(run, clean) == {("value_shift", metric)}


def test_schema_rule_missing_renamed_and_retyped(clean):
    missing = monday()
    del missing["types"]["Airport_fee"], missing["nulls"]["Airport_fee"]
    assert fired(missing, clean) == {("schema_change", "Airport_fee")}

    renamed = copy.deepcopy(missing)  # only the case differs
    renamed["types"]["airport_fee"], renamed["nulls"]["airport_fee"] = "double", 3.0
    assert fired(renamed, clean) == {("schema_change", "Airport_fee"), ("schema_change", "airport_fee")}

    retyped = monday()
    retyped["types"]["fare_amount"] = "string"
    assert fired(retyped, clean) == {("schema_change", "fare_amount")}


def test_schema_rule_cannot_be_switched_off(clean):
    run = monday()
    del run["types"]["Airport_fee"], run["nulls"]["Airport_fee"]
    huge = {"spreads": 1e9, "null_rise": 1e9, "minimum": {k: 1e9 for k in SETTINGS["minimum"]}}
    assert [m[2] for m in detect.measure(run, clean) if detect.is_finding(m, huge)] == [math.inf]


def test_forest_scores_an_odd_day_higher_and_accepts_unmeasured_metrics(clean):
    forest = detect.Forest(clean)
    odd = {**monday(), "raw_rows": 20_000, "raw_mean_fare": 40.0, "raw_invalid_pct": 40.0}
    assert forest.score(odd) > forest.score(monday())
    assert forest.score({**monday(), "raw_mean_fare": None}) > 0
