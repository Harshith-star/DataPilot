import evaluate_agent as ev


def test_baseline_maps_findings_to_causes():
    assert ev.baseline({"null_pct"}) == "nulls"
    assert ev.baseline({"row_count_drop"}) == "missing_rows"
    assert ev.baseline({"value_shift", "invalid_pct", "schema_change"}) == "renamed_column"
    assert ev.baseline({"invalid_pct"}) == ev.baseline(set()) == ev.NO_FAULT


def test_quote_must_come_from_the_named_tool():
    outputs = [("read_logs", "INFO received count: 90 rows"), ("get_findings", "raw_rows is 90")]
    assert ev.quote_found({"tool": "read_logs", "quote": "received  count: 90"}, outputs)
    assert not ev.quote_found({"tool": "get_findings", "quote": "received count: 90"}, outputs)
    assert not ev.quote_found({"tool": "read_logs", "quote": "received count: 91"}, outputs)
