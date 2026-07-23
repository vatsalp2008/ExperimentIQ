-- ExperimentIQ raw-layer DDL (DuckDB dialect).
-- Types adapted from the Postgres/BigQuery spec:
--   UUID        -> VARCHAR (DuckDB has a UUID type but VARCHAR keeps joins simple)
--   TIMESTAMPTZ -> TIMESTAMPTZ (TIMESTAMP WITH TIME ZONE)
--   JSONB       -> JSON
--   TEXT[]      -> VARCHAR[]

CREATE SCHEMA IF NOT EXISTS raw;

-- User events (from simulator -> warehouse; Kafka is a later phase).
CREATE TABLE IF NOT EXISTS raw.events (
    event_id     VARCHAR,
    user_id      VARCHAR,
    session_id   VARCHAR,
    event_type   VARCHAR,     -- 'pageview', 'click', 'add_to_cart', 'purchase'
    page         VARCHAR,
    revenue      DOUBLE,      -- NULL unless event_type = 'purchase'
    ts           TIMESTAMPTZ, -- event time ('timestamp' is reserved-ish; use ts)
    device_type  VARCHAR,     -- 'mobile', 'desktop', 'tablet'
    country      VARCHAR,
    is_bot       BOOLEAN,     -- simulated bot traffic (filtered in staging)
    received_at  TIMESTAMPTZ  -- warehouse ingestion time (late-arrival detection)
);

-- Experiment assignments (from the assignment logic).
CREATE TABLE IF NOT EXISTS raw.assignments (
    assignment_id VARCHAR,
    experiment_id VARCHAR,
    user_id       VARCHAR,
    variant       VARCHAR,    -- 'control', 'treatment'
    assigned_at   TIMESTAMPTZ,
    eligibility   JSON        -- why the user was eligible
);

-- Experiment definitions.
CREATE TABLE IF NOT EXISTS raw.experiments (
    experiment_id     VARCHAR PRIMARY KEY,
    name              VARCHAR,
    hypothesis        VARCHAR,
    primary_metric    VARCHAR,
    guardrail_metrics VARCHAR[],
    traffic_split     DOUBLE,   -- 0.0-1.0 (fraction in treatment)
    start_date        TIMESTAMPTZ,
    end_date          TIMESTAMPTZ,
    status            VARCHAR   -- 'draft','running','stopped','shipped','rolled_back'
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
