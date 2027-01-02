-- ExperimentIQ raw-layer DDL (DuckDB dialect).
-- Types adapted from the Postgres/BigQuery spec:
--   UUID        -> VARCHAR (DuckDB has a UUID type but VARCHAR keeps joins simple)
--   TIMESTAMPTZ -> TIMESTAMP (tz-naive UTC; keeps cast-to-date deterministic
--                  regardless of the session timezone -- see ADR-008)
--   JSONB       -> JSON
--   TEXT[]      -> VARCHAR[]

CREATE SCHEMA IF NOT EXISTS raw;

-- User events (from the simulator, directly or through Kafka).
CREATE TABLE IF NOT EXISTS raw.events (
    event_id     VARCHAR,
    user_id      VARCHAR,
    session_id   VARCHAR,
    event_type   VARCHAR,     -- 'pageview', 'click', 'add_to_cart', 'purchase'
    page         VARCHAR,
    revenue      DOUBLE,      -- NULL unless event_type = 'purchase'
    ts           TIMESTAMP, -- event time ('timestamp' is reserved-ish; use ts)
    device_type  VARCHAR,     -- 'mobile', 'desktop', 'tablet'
    country      VARCHAR,
    is_bot       BOOLEAN,     -- simulated bot traffic (filtered in staging)
    received_at  TIMESTAMP,   -- warehouse ingestion time (late-arrival detection)
    load_time_ms DOUBLE,      -- how long a page took to load; NULL if not measured
    is_error     BOOLEAN,     -- the page failed to load; NULL if not recorded
    loaded_at    TIMESTAMP DEFAULT make_timestamp(epoch_us(now()))  -- when this row was stored
);

-- Experiment assignments (from the assignment logic).
CREATE TABLE IF NOT EXISTS raw.assignments (
    assignment_id VARCHAR,
    experiment_id VARCHAR,
    user_id       VARCHAR,
    variant       VARCHAR,    -- 'control', 'treatment'
    assigned_at   TIMESTAMP,
    eligibility   JSON,       -- why the user was eligible
    loaded_at     TIMESTAMP DEFAULT make_timestamp(epoch_us(now()))
);

-- Experiment definitions.
CREATE TABLE IF NOT EXISTS raw.experiments (
    experiment_id     VARCHAR PRIMARY KEY,
    name              VARCHAR,
    hypothesis        VARCHAR,
    primary_metric    VARCHAR,
    guardrail_metrics VARCHAR[],
    traffic_split     DOUBLE,   -- 0.0-1.0 (fraction in treatment)
    min_effect        DOUBLE,   -- smallest relative change worth detecting (0.10 = 10%)
    start_date        TIMESTAMP,
    end_date          TIMESTAMP,
    status            VARCHAR,  -- 'draft','running','stopped','shipped','rolled_back','archived'
    targeting         JSON      -- who can take part (assignment_service/eligibility.py); NULL: everybody
);

-- Pre-experiment covariate data (for CUPED).
CREATE TABLE IF NOT EXISTS raw.user_covariates (
    user_id           VARCHAR,
    pre_exp_revenue   DOUBLE,   -- revenue in 14 days before experiment
    pre_exp_sessions  INTEGER,
    pre_exp_purchases INTEGER,
    account_age_days  INTEGER,
    country           VARCHAR,
    device_type       VARCHAR
);

-- Append-only version history of experiment definitions (config governance).
-- raw.experiments holds the CURRENT config; this table keeps every published
-- version so downstream teams can see how an experiment's definition evolved.
CREATE TABLE IF NOT EXISTS raw.experiment_versions (
    experiment_id     VARCHAR,
    version           INTEGER,
    name              VARCHAR,
    hypothesis        VARCHAR,
    primary_metric    VARCHAR,
    guardrail_metrics VARCHAR[],
    traffic_split     DOUBLE,
    min_effect        DOUBLE,
    status            VARCHAR,
    config_hash       VARCHAR,     -- md5 of the config; unchanged config = same hash
    created_at        TIMESTAMP,
    targeting         JSON
);

-- What the dbt models were last built from: one row, written by dbt_build.py. The next
-- build compares it with the tables above. If only new rows have arrived, it adds them.
-- Otherwise it starts over.
CREATE TABLE IF NOT EXISTS raw.last_build (
    built_at      TIMESTAMP,
    code          VARCHAR,    -- hash of the models; NULL if data arrived during the build
    until         TIMESTAMP,  -- the newest loaded_at
    n_events      BIGINT,
    n_assignments BIGINT,
    ends          STRUCT(experiment_id VARCHAR, end_date TIMESTAMP)[]
);

-- What is newer than the first warehouses. Every program that writes runs this file
-- first (see db.py), so an older warehouse gets these columns without losing its data.
ALTER TABLE raw.events ADD COLUMN IF NOT EXISTS load_time_ms DOUBLE;
ALTER TABLE raw.events ADD COLUMN IF NOT EXISTS is_error BOOLEAN;
ALTER TABLE raw.events ADD COLUMN IF NOT EXISTS loaded_at TIMESTAMP DEFAULT make_timestamp(epoch_us(now()));
ALTER TABLE raw.assignments ADD COLUMN IF NOT EXISTS loaded_at TIMESTAMP DEFAULT make_timestamp(epoch_us(now()));
ALTER TABLE raw.experiments ADD COLUMN IF NOT EXISTS targeting JSON;
ALTER TABLE raw.experiment_versions ADD COLUMN IF NOT EXISTS targeting JSON;
