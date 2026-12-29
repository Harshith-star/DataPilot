-- Everything the LLM's tools can read: the run in current_case and the normal
-- days BEFORE it. Scenario names and load times are left out, because they would
-- show which runs are test copies. {schema} is filled in by investigate.py.
CREATE SCHEMA IF NOT EXISTS {schema};

CREATE OR REPLACE VIEW {schema}.runs AS
SELECT d.run_date, d.scenario_id = c.scenario_id AND d.run_date = c.run_date AS is_current,
       to_char(d.run_date, 'FMDay') AS weekday, extract(isodow FROM d.run_date) >= 6 AS is_weekend,
       raw_rows, raw_duplicates, 100.0 * raw_duplicates / nullif(raw_rows, 0) AS raw_duplicate_pct,
       raw_null_pct, raw_mean_fare, raw_median_fare, raw_mean_distance, raw_median_distance,
       raw_invalid_rows, raw_invalid_pct, raw_fare_not_positive, raw_distance_not_positive,
       raw_distance_over_max, raw_dropoff_not_after_pickup, clean_rows, clean_mean_fare,
       clean_mean_distance
FROM daily_summary d, current_case c
WHERE (d.scenario_id, d.run_date) = (c.scenario_id, c.run_date)
   OR (d.scenario_id = 'clean' AND d.run_date < c.run_date);

CREATE OR REPLACE VIEW {schema}.run_columns AS
SELECT s.run_date, s.run_date = c.run_date AS is_current, position, column_name, data_type, raw_null_pct
FROM schema_snapshot s, current_case c
WHERE (s.scenario_id, s.run_date) = (c.scenario_id, c.run_date)
   OR (s.scenario_id = 'clean' AND s.run_date < c.run_date);

CREATE OR REPLACE VIEW {schema}.run_hours AS
SELECT h.run_date, h.run_date = c.run_date AS is_current, hour, clean_rows, clean_mean_fare,
       clean_mean_distance
FROM hourly_aggregates h, current_case c
WHERE (h.scenario_id, h.run_date) = (c.scenario_id, c.run_date)
   OR (h.scenario_id = 'clean' AND h.run_date < c.run_date);

CREATE OR REPLACE VIEW {schema}.run_logs AS
SELECT l.run_date, l.run_date = c.run_date AS is_current, line, logged_at, level, message
FROM ingest_logs l, current_case c
WHERE (l.scenario_id, l.run_date) = (c.scenario_id, c.run_date)
   OR (l.scenario_id = 'clean' AND l.run_date < c.run_date);

-- Rules only: the Isolation Forest is an experiment, not part of the detector.
CREATE OR REPLACE VIEW {schema}.run_findings AS
SELECT f.rule, f.subject, f.message
FROM findings f JOIN current_case c USING (scenario_id, run_date)
WHERE f.version = 2 AND f.detector = 'rules';

GRANT USAGE ON SCHEMA {schema} TO datapilot_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA {schema} TO datapilot_reader;
