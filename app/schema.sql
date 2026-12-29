-- scenario_id is 'clean' for real data; fault-injected copies have their own IDs.
-- raw_*   = measured before cleaning
-- clean_* = measured after cleaning
CREATE TABLE IF NOT EXISTS daily_summary (
    scenario_id         text NOT NULL DEFAULT 'clean',
    run_date            date NOT NULL,
    raw_rows            bigint NOT NULL,
    raw_null_pct        double precision,  -- % of all cells; per column is in schema_snapshot
    raw_mean_fare       double precision,
    raw_median_fare     double precision,
    raw_mean_distance   double precision,  -- miles
    raw_median_distance double precision,
    raw_invalid_rows    bigint,            -- rows removed by cleaning
    raw_invalid_pct     double precision,
    -- Rows breaking each rule. One row can break several, so these can add up
    -- to more than raw_invalid_rows.
    raw_duplicates                bigint NOT NULL,  -- extra copies of an identical row
    raw_fare_not_positive         bigint,           -- includes null
    raw_distance_not_positive     bigint,           -- includes null
    raw_distance_over_max         bigint,
    raw_dropoff_not_after_pickup  bigint,           -- includes null
    clean_rows          bigint NOT NULL,
    clean_mean_fare     double precision,
    clean_mean_distance double precision,
    load_seconds        double precision NOT NULL,  -- read + clean + aggregate
    loaded_at           timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (scenario_id, run_date)
);

CREATE TABLE IF NOT EXISTS hourly_aggregates (
    scenario_id         text NOT NULL DEFAULT 'clean',
    run_date            date NOT NULL,
    hour                smallint NOT NULL,
    clean_rows          bigint NOT NULL,
    clean_mean_fare     double precision,
    clean_mean_distance double precision,
    PRIMARY KEY (scenario_id, run_date, hour)
);

CREATE TABLE IF NOT EXISTS schema_snapshot (
    scenario_id text NOT NULL DEFAULT 'clean',
    run_date    date NOT NULL,
    position    smallint NOT NULL,
    column_name text NOT NULL,
    data_type   text NOT NULL,
    raw_null_pct double precision,
    PRIMARY KEY (scenario_id, run_date, column_name)
);

-- One row per attempt, so re-runs and failures stay visible.
CREATE TABLE IF NOT EXISTS run_logs (
    run_id      bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    scenario_id text NOT NULL DEFAULT 'clean',
    run_date    date NOT NULL,
    status      text NOT NULL,
    started_at  timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    message     text
);

-- Simulated logs of the ingestion step that delivered each day's file.
CREATE TABLE IF NOT EXISTS ingest_logs (
    scenario_id text NOT NULL,
    run_date    date NOT NULL,
    line        smallint NOT NULL,
    logged_at   timestamp NOT NULL,
    level       text NOT NULL,
    message     text NOT NULL,
    PRIMARY KEY (scenario_id, run_date, line)
);

-- Frozen settings of each detector version.
CREATE TABLE IF NOT EXISTS detector_settings (
    version  smallint PRIMARY KEY,
    settings jsonb NOT NULL
);

CREATE TABLE IF NOT EXISTS findings (
    version     smallint NOT NULL,  -- detector version
    scenario_id text NOT NULL,
    run_date    date NOT NULL,
    detector    text NOT NULL,  -- rules or ml
    rule        text NOT NULL,
    subject     text NOT NULL,  -- column or metric
    message     text NOT NULL,
    PRIMARY KEY (version, scenario_id, run_date, detector, rule, subject)
);

-- Runs the agent is evaluated on. Holds no labels.
CREATE TABLE IF NOT EXISTS agent_cases (
    case_set    text NOT NULL,  -- dev or final
    position    smallint NOT NULL,
    scenario_id text NOT NULL,
    run_date    date NOT NULL,
    PRIMARY KEY (case_set, position)
);

-- The one run the agent's views show, plus the days before it.
CREATE TABLE IF NOT EXISTS current_case (
    only_row    boolean PRIMARY KEY DEFAULT true CHECK (only_row),
    scenario_id text NOT NULL,
    run_date    date NOT NULL
);

CREATE TABLE IF NOT EXISTS investigations (
    investigation_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    case_set      text,           -- null for a single run
    scenario_id   text NOT NULL,
    run_date      date NOT NULL,
    model         text NOT NULL,
    code_hash     text NOT NULL,  -- prompt, tools and settings used
    status        text NOT NULL DEFAULT 'running',  -- running, done, invalid or failed
    started_at    timestamptz NOT NULL DEFAULT now(),
    seconds       double precision,
    input_tokens  bigint,
    output_tokens bigint,         -- includes thinking
    cost_usd      double precision,  -- estimate at paid-tier prices
    diagnosis     jsonb,
    error         text,
    decision      text CHECK (decision IN ('approved', 'rejected')),
    decision_note text,
    decided_at    timestamptz
);

CREATE TABLE IF NOT EXISTS investigation_steps (
    investigation_id bigint NOT NULL REFERENCES investigations,
    step          smallint NOT NULL,
    kind          text NOT NULL,  -- model, tool or report
    name          text NOT NULL,
    input         text,
    output        text NOT NULL,
    input_tokens  bigint NOT NULL DEFAULT 0,
    output_tokens bigint NOT NULL DEFAULT 0,
    cost_usd      double precision NOT NULL DEFAULT 0,
    seconds       double precision NOT NULL,
    PRIMARY KEY (investigation_id, step)
);
