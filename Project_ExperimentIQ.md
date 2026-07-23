# ExperimentIQ — Production-Grade Experimentation & Analytics Platform
## Complete Project Specification & Build Prompt

---

## PROJECT IDENTITY

**Name:** ExperimentIQ  
**Tagline:** End-to-end A/B testing and causal inference platform with a SQL-native analytics backbone — built for experimentation at scale  
**GitHub Repo:** `github.com/vatsalp2008/ExperimentIQ`  
**Timeline:** 8–10 weeks  
**Stack Headline:** Python · dbt · DuckDB/Snowflake · FastAPI · React · PostgreSQL · Apache Kafka · Statsmodels  

---

## WHAT THIS PROJECT IS

ExperimentIQ is a production-grade experimentation platform that handles the full lifecycle of a data-driven experiment — from definition and traffic assignment through metric computation, statistical testing, and causal analysis — with every analytical operation built SQL-natively on top of a modern data warehouse. It mirrors the internal experimentation infrastructure at Airbnb (Minerva + Experimentation Platform), Uber (XP), Netflix (Experimentation Platform), and Stripe (Railyard) — the systems that power every product decision at those companies.

This is not a statistics tutorial or a dashboard demo. Every layer is built with production concerns: proper randomization, variance reduction via CUPED, sequential testing with alpha spending, multiple testing correction, novelty effect detection, causal inference for non-randomized settings, dbt transformation layer with tests and lineage, query optimization on millions of rows, and a React dashboard surfacing experiment health in real time.

---

## PROBLEM STATEMENT

Running experiments sounds simple — split users, measure a metric, check if p < 0.05. In practice, companies fail at this in four ways:

1. **Statistical errors** — underpowered tests, peeking at results early, ignoring multiple comparisons, misinterpreting p-values. Most A/B tests in industry are run incorrectly.
2. **Data pipeline errors** — metric definitions are inconsistent, assignment logs are incomplete, data arrives late. The experiment result is only as good as the pipeline feeding it.
3. **Causal validity errors** — novelty effects inflate early results, network effects contaminate control groups, external factors confound the measurement.
4. **Scalability errors** — naive SQL queries computing experiment metrics on 100M rows take hours. A/B test results that arrive two weeks late are useless.

ExperimentIQ solves all four systematically, with documented solutions that map to how Airbnb, Uber, and Netflix have solved the same problems.

---

## ARCHITECTURE OVERVIEW

```
[Event Simulator]
  └── Generates user events: pageview, click, purchase, session
      Publishes to Kafka at configurable rate (10K–100K events/sec)
              │
              ▼
[Assignment Service]
  └── FastAPI microservice
      - Consistent hashing for user → variant assignment
      - Experiment eligibility rules (new users only, country filter, etc.)
      - Writes assignment log to PostgreSQL
      - Publishes assignment events to Kafka
              │
              ▼
[Data Warehouse Layer]
  ├── Raw tables: events, assignments, users
  ├── dbt transformation layer:
  │     ├── Staging models (clean, type-cast, deduplicate)
  │     ├── Intermediate models (session reconstruction, funnel steps)
  │     └── Mart models (experiment metrics, user-level aggregates)
  └── DuckDB (local dev) / Snowflake (production-scale demo)
              │
              ▼
[Metrics Engine]
  └── SQL-native metric computation:
      - Mean metrics (revenue, session duration)
      - Ratio metrics (conversion rate, CTR)
      - Percentile metrics (p50/p95 latency)
      - Guardrail metrics (error rate, load time)
              │
              ▼
[Statistical Engine]
  ├── Power analysis + sample size calculator
  ├── T-test, Mann-Whitney U (non-parametric)
  ├── CUPED variance reduction
  ├── Sequential testing (alpha spending — O'Brien-Fleming)
  ├── Multiple testing correction (Bonferroni, Benjamini-Hochberg)
  ├── Novelty effect detection (time-decay analysis)
  └── Causal inference layer:
        ├── Difference-in-Differences
        └── Propensity Score Matching
              │
              ▼
[FastAPI Backend]
  ├── Experiment CRUD (create, start, stop, archive)
  ├── Results API (metrics, significance, confidence intervals)
  ├── Health API (SRM check, assignment balance)
  └── WebSocket: real-time metric updates during live experiments
              │
              ▼
[React Dashboard]
  ├── Experiment builder (define metrics, traffic split, duration)
  ├── Live results panel (metric delta, CI, p-value, power)
  ├── Diagnostic panel (SRM check, novelty curve, assignment balance)
  ├── Causal inference panel (DiD, PSM results)
  └── Query explorer (run SQL against warehouse directly)
```

---

## TECH STACK — FULL SPECIFICATION

### Data Layer
| Component | Technology | Why |
|---|---|---|
| Event streaming | Apache Kafka | Industry standard; decouples event producers from warehouse |
| Data warehouse | DuckDB (local) + Snowflake (scale demo) | DuckDB: zero-infrastructure, columnar, fast; Snowflake: production relevance |
| Transformation | dbt Core | Industry standard ELT; models, tests, lineage, documentation |
| Assignment store | PostgreSQL | ACID guarantees on experiment assignments; no double-assignment |
| Cache | Redis | Experiment config cache; sub-millisecond assignment lookups |

### Statistical Engine
| Component | Technology | Why |
|---|---|---|
| Statistics | Statsmodels + SciPy | Production-grade statistical functions |
| Causal inference | DoWhy + EconML | Microsoft's causal inference libraries; industry used |
| Numerical computing | NumPy + Pandas | Standard |
| Experiment tracking | MLflow | Track experiment variants, metrics, statistical results |

### Application Layer
| Component | Technology | Why |
|---|---|---|
| Backend | FastAPI | Async, fast, OpenAPI docs auto-generated |
| Event simulator | Python + Faker | Realistic user behavior simulation |
| Assignment service | FastAPI + consistent hashing | Stateless, horizontally scalable |

### Frontend
| Component | Technology | Why |
|---|---|---|
| Framework | React 19 + TypeScript | Type-safe, component-driven |
| Charts | Recharts + D3.js | Time-series metric curves, distribution plots |
| State | Zustand | WebSocket-friendly |
| Styling | Tailwind CSS | Fast, consistent |

### Infrastructure
| Component | Technology | Why |
|---|---|---|
| Containerization | Docker + Docker Compose | Single-command local setup |
| Orchestration | Makefile | Reproducible dev workflow |
| CI | GitHub Actions | Auto-run dbt tests + statistical unit tests on PR |
| Documentation | dbt docs | Auto-generated data lineage and model docs |

---

## DATA MODEL

### Raw Layer (source tables)

```sql
-- User events (from Kafka → warehouse)
CREATE TABLE raw.events (
    event_id        UUID,
    user_id         UUID,
    session_id      UUID,
    event_type      TEXT,       -- 'pageview', 'click', 'add_to_cart', 'purchase'
    page            TEXT,
    revenue         NUMERIC,    -- NULL unless event_type = 'purchase'
    timestamp       TIMESTAMPTZ,
    device_type     TEXT,       -- 'mobile', 'desktop', 'tablet'
    country         TEXT,
    received_at     TIMESTAMPTZ -- warehouse ingestion time (for late arrival detection)
);

-- Experiment assignments (from Assignment Service)
CREATE TABLE raw.assignments (
    assignment_id   UUID,
    experiment_id   TEXT,
    user_id         UUID,
    variant         TEXT,       -- 'control', 'treatment'
    assigned_at     TIMESTAMPTZ,
    eligibility     JSONB       -- why user was eligible
);

-- Experiment definitions
CREATE TABLE raw.experiments (
    experiment_id   TEXT PRIMARY KEY,
    name            TEXT,
    hypothesis      TEXT,
    primary_metric  TEXT,
    guardrail_metrics TEXT[],
    traffic_split   NUMERIC,    -- 0.0–1.0 (fraction in treatment)
    start_date      TIMESTAMPTZ,
    end_date        TIMESTAMPTZ,
    status          TEXT        -- 'draft', 'running', 'stopped', 'shipped', 'rolled_back'
);

-- Pre-experiment covariate data (for CUPED)
CREATE TABLE raw.user_covariates (
    user_id         UUID,
    pre_exp_revenue NUMERIC,    -- revenue in 14 days before experiment
    pre_exp_sessions INTEGER,
    pre_exp_purchases INTEGER,
    account_age_days INTEGER,
    country         TEXT,
    device_type     TEXT
);
```

### dbt Transformation Layer

```
models/
├── staging/
│   ├── stg_events.sql          -- deduplicate, type-cast, filter bots
│   ├── stg_assignments.sql     -- deduplicate, validate experiment_id
│   └── stg_experiments.sql     -- parse experiment config
│
├── intermediate/
│   ├── int_sessions.sql        -- reconstruct sessions (30-min inactivity timeout)
│   ├── int_user_funnel.sql     -- per-user funnel: pageview → cart → purchase
│   ├── int_experiment_users.sql -- users eligible + assigned per experiment
│   └── int_late_arrivals.sql   -- events arriving after assignment (for exclusion)
│
└── marts/
    ├── experiment_metrics.sql  -- primary: per-user metric values per experiment
    ├── experiment_summary.sql  -- aggregate: mean, stddev, N per variant
    ├── metric_timeseries.sql   -- daily metric values per variant (for novelty curve)
    ├── srm_check.sql           -- sample ratio mismatch diagnostic
    └── guardrail_metrics.sql   -- guardrail metric values per variant
```

### Key dbt Model: experiment_metrics.sql
```sql
-- This is the core model. Everything statistical runs on top of this.
-- One row per user per experiment. SQL-native, no Python needed.

WITH assigned_users AS (
    SELECT
        a.user_id,
        a.experiment_id,
        a.variant,
        a.assigned_at,
        e.end_date
    FROM {{ ref('stg_assignments') }} a
    JOIN {{ ref('stg_experiments') }} e USING (experiment_id)
),

post_assignment_events AS (
    SELECT
        ev.user_id,
        ev.event_type,
        ev.revenue,
        ev.timestamp,
        au.experiment_id,
        au.variant
    FROM {{ ref('stg_events') }} ev
    JOIN assigned_users au USING (user_id)
    -- Only count events AFTER assignment (causal validity)
    WHERE ev.timestamp >= au.assigned_at
      AND ev.timestamp <= au.end_date
),

user_metrics AS (
    SELECT
        user_id,
        experiment_id,
        variant,
        COUNT(DISTINCT session_id)                          AS sessions,
        COUNT(CASE WHEN event_type = 'purchase' THEN 1 END) AS purchases,
        SUM(CASE WHEN event_type = 'purchase' THEN revenue ELSE 0 END) AS revenue,
        MAX(CASE WHEN event_type = 'purchase' THEN 1 ELSE 0 END) AS converted,
        COUNT(CASE WHEN event_type = 'click' THEN 1 END)    AS clicks,
        COUNT(CASE WHEN event_type = 'pageview' THEN 1 END) AS pageviews
    FROM post_assignment_events
    GROUP BY 1, 2, 3
)

SELECT
    um.*,
    -- Ratio metrics computed safely
    SAFE_DIVIDE(um.clicks, NULLIF(um.pageviews, 0))         AS ctr,
    SAFE_DIVIDE(um.purchases, NULLIF(um.sessions, 0))       AS purchase_rate,
    -- Covariate for CUPED
    uc.pre_exp_revenue
FROM user_metrics um
LEFT JOIN {{ ref('stg_user_covariates') }} uc USING (user_id)
```

---

## STATISTICAL ENGINE — DETAILED SPEC

This is the layer that separates ExperimentIQ from every other "A/B test dashboard" project.

### Module 1: Power Analysis + Sample Size Calculator
```python
class PowerAnalyzer:
    def calculate_sample_size(
        self,
        baseline_rate: float,       # Current conversion rate (e.g., 0.05)
        mde: float,                 # Minimum detectable effect (e.g., 0.02 = 2pp lift)
        alpha: float = 0.05,        # Type I error rate
        power: float = 0.80,        # 1 - Type II error rate
        test_type: str = 'two_sided'
    ) -> SampleSizeResult:
        # Returns: n_per_variant, total_n, estimated_days_to_significance
        # Uses: scipy.stats.norm for z-score calculation
        # Documents: why underpowered tests are dangerous (false negatives)

    def runtime_power_check(
        self,
        experiment_id: str,
        current_n: int
    ) -> PowerCheckResult:
        # Real-time: are we on track to hit required sample size?
        # Warns if experiment is running underpowered
```

### Module 2: Core Hypothesis Testing
```python
class HypothesisTester:
    def t_test(
        self,
        control: np.ndarray,
        treatment: np.ndarray,
        alpha: float = 0.05
    ) -> TestResult:
        # Welch's t-test (unequal variance — always safer than Student's)
        # Returns: t_stat, p_value, ci_lower, ci_upper, effect_size (Cohen's d)

    def mann_whitney(
        self,
        control: np.ndarray,
        treatment: np.ndarray
    ) -> TestResult:
        # Non-parametric: use when metric is skewed (revenue almost always is)
        # Returns: u_stat, p_value, rank_biserial_correlation

    def delta_method_ratio(
        self,
        control_num: np.ndarray, control_denom: np.ndarray,
        treatment_num: np.ndarray, treatment_denom: np.ndarray
    ) -> TestResult:
        # For ratio metrics (CTR = clicks/pageviews)
        # Naive t-test on ratios is WRONG — delta method is correct
        # This is what Airbnb and Netflix actually do
```

### Module 3: CUPED Variance Reduction
```python
class CUPEDReducer:
    """
    Controlled-experiment Using Pre-Experiment Data (CUPED)
    Published by Microsoft Research (Deng et al., 2013)
    Used in production at: Airbnb, Netflix, Booking.com, Microsoft
    
    Core idea: use pre-experiment behavior to reduce metric variance,
    increasing statistical power without collecting more data.
    
    Y_cuped = Y - θ * (X - E[X])
    where:
        Y = post-experiment metric (e.g., revenue)
        X = pre-experiment covariate (e.g., pre-exp revenue)
        θ = Cov(Y, X) / Var(X)  [OLS coefficient]
    
    Effect: reduces variance by (1 - ρ²) where ρ = correlation(Y, X)
    Typical variance reduction: 20-50% on revenue metrics
    Equivalent to: running a longer experiment without extra time
    """

    def apply(
        self,
        control_df: pd.DataFrame,
        treatment_df: pd.DataFrame,
        metric_col: str,
        covariate_col: str
    ) -> CUPEDResult:
        # Returns: adjusted_control, adjusted_treatment, variance_reduction_pct
        # Then run standard t-test on adjusted values
```

### Module 4: Sequential Testing
```python
class SequentialTester:
    """
    Problem: Peeking at experiment results and stopping early inflates Type I error.
    If you check daily and stop when p < 0.05, true false positive rate → ~30%.
    
    Solution: Alpha spending functions that maintain overall α = 0.05
    across all interim looks.
    
    Methods implemented:
    - O'Brien-Fleming: conservative early, liberal late (most common)
    - Pocock: equal alpha spend at each look
    - Always-valid p-values (mSPRT — mixture Sequential Probability Ratio Test)
    
    Used at: Airbnb, Netflix, Optimizely, Statsig
    """

    def obrien_fleming_boundary(
        self,
        n_looks: int,
        alpha: float = 0.05
    ) -> List[float]:
        # Returns alpha boundary for each interim look
        # e.g., [0.0001, 0.004, 0.019, 0.043, 0.050] for 5 looks

    def always_valid_pvalue(
        self,
        control: np.ndarray,
        treatment: np.ndarray,
        rho: float = 0.5          # mSPRT mixing parameter
    ) -> float:
        # p-value that is valid at any sample size
        # Can peek anytime without inflating Type I error
```

### Module 5: Multiple Testing Correction
```python
class MultipleTestingCorrector:
    """
    Problem: Testing 10 metrics at α=0.05 gives ~40% chance of at least
    one false positive. Most experiment dashboards ignore this.
    
    Methods:
    - Bonferroni: conservative, controls FWER (use for guardrail metrics)
    - Benjamini-Hochberg: controls FDR (use for exploratory metrics)
    - Holm-Bonferroni: step-down, more powerful than Bonferroni
    """

    def bonferroni(self, p_values: List[float], alpha: float = 0.05) -> List[bool]:
        # Returns: reject null for each test?

    def benjamini_hochberg(self, p_values: List[float], alpha: float = 0.05) -> List[bool]:
        # BH procedure: rank p-values, find largest k where p(k) ≤ k/m * α
```

### Module 6: Sample Ratio Mismatch (SRM) Detection
```python
class SRMDetector:
    """
    Sample Ratio Mismatch: actual traffic split ≠ configured split.
    e.g., configured 50/50 but got 52/48.
    
    SRM indicates a bug in assignment, logging, or data pipeline.
    ANY experiment with SRM should be invalidated — results are unreliable.
    
    Used as a mandatory pre-check at: Microsoft, LinkedIn, Airbnb
    """

    def check(
        self,
        control_n: int,
        treatment_n: int,
        expected_split: float = 0.5,
        alpha: float = 0.01       # Strict threshold — SRM is a pipeline bug
    ) -> SRMResult:
        # Chi-square test on observed vs expected assignment counts
        # Returns: is_srm, chi2_stat, p_value, observed_split, expected_split
```

### Module 7: Novelty Effect Detection
```python
class NoveltyEffectDetector:
    """
    Problem: Users behave differently when they see something new.
    A feature may show +5% CTR in week 1 but return to baseline by week 3.
    Shipping based on week-1 results is dangerous.
    
    Detection method:
    - Split experiment duration into weekly cohorts
    - Measure treatment effect for users exposed in week 1 vs week 2 vs week 3
    - If effect decays over time → novelty effect present
    - Decision: extend experiment until effect stabilizes
    """

    def analyze(
        self,
        experiment_id: str,
        metric: str,
        window_days: int = 7
    ) -> NoveltyResult:
        # Returns: effect_by_cohort, is_novelty_present, recommended_min_duration
        # Plots: time-decay curve of treatment effect
```

### Module 8: Causal Inference Layer
```python
class CausalInferenceEngine:
    """
    For situations where randomized A/B testing is impossible:
    - Feature already shipped to all users (can't have control group)
    - External event (policy change, competitor outage)
    - Ethical constraints on randomization
    
    Methods:
    """

    def difference_in_differences(
        self,
        df: pd.DataFrame,
        treated_group: str,
        control_group: str,
        pre_period: Tuple[date, date],
        post_period: Tuple[date, date],
        metric: str
    ) -> DIDResult:
        """
        DiD estimate: (treated_post - treated_pre) - (control_post - control_pre)
        Assumption: parallel trends (validate visually + statistically)
        Use case: measure impact of a feature shipped to one country
        """

    def propensity_score_matching(
        self,
        df: pd.DataFrame,
        treatment_col: str,
        covariates: List[str],
        metric: str,
        n_neighbors: int = 1
    ) -> PSMResult:
        """
        Match treated users to similar untreated users based on
        pre-treatment characteristics. Estimate ATT (Average Treatment Effect
        on the Treated).
        Use case: compare users who opted in to a feature vs. similar
        users who didn't, without randomization.
        """
```

---

## EVENT SIMULATOR — DETAILED SPEC

Generates realistic user behavior data to populate the platform.

```python
class EcommerceSimulator:
    """
    Simulates an e-commerce platform with:
    - 100K synthetic users with stable behavioral profiles
    - Realistic conversion funnel: pageview → click → add_to_cart → purchase
    - Treatment effect injection: treatment users have configurable lift
    - Novelty effect: initial lift decays to true effect over 14 days
    - Seasonality: weekend traffic boost, daily patterns
    - Bot traffic: 2% of events (filtered in dbt staging)
    """

    FUNNEL_RATES = {
        'control': {
            'click_through': 0.12,
            'add_to_cart': 0.08,
            'purchase': 0.03,
            'avg_revenue': 45.00
        },
        'treatment': {
            'click_through': 0.134,  # +11.7% lift — detectable but realistic
            'add_to_cart': 0.088,
            'purchase': 0.033,
            'avg_revenue': 47.25
        }
    }

    def generate_day(
        self,
        date: date,
        experiment_id: str,
        n_users_active: int = 5000
    ) -> List[Event]:
        # Returns list of events for one day
        # Injects novelty effect: lift starts at 2x true_lift, decays to true_lift by day 14
        # Publishes to Kafka topic: raw-events
```

---

## REACT DASHBOARD — PANEL SPEC

### Panel 1: Experiment Builder
- Name, hypothesis, primary metric selector
- Guardrail metrics (multi-select)
- Traffic split slider (10%–50% treatment)
- Power calculator: input MDE → outputs required sample size + estimated days
- Start / Stop / Archive controls

### Panel 2: Live Results
- Primary metric: treatment vs. control mean, absolute delta, relative lift %
- Confidence interval bar (95% CI)
- P-value with significance indicator (green / yellow / red)
- CUPED toggle: show raw vs. variance-reduced results side by side
- Sequential testing boundary chart: p-value over time vs. O'Brien-Fleming boundary
- "Safe to call" indicator: powered + past novelty period + no SRM

### Panel 3: Diagnostics
- SRM check: observed split vs. configured split + chi-square result
- Assignment balance over time (daily assignment counts per variant)
- Novelty effect curve: treatment lift by exposure cohort
- Late arrival analysis: % events arriving >24h after assignment

### Panel 4: Causal Inference
- DiD panel: pre/post metric trends for treated vs. control group
- Parallel trends validation chart
- PSM panel: covariate balance before/after matching (standardized mean differences)
- ATT estimate with confidence interval

### Panel 5: SQL Query Explorer
- Direct SQL interface against DuckDB warehouse
- Pre-built query templates:
  - "Show me daily conversion rate by variant"
  - "Find users who triggered multiple assignments"
  - "Compute p99 revenue by country and variant"
- Query execution plan viewer (EXPLAIN output)
- Performance comparison: naive query vs. optimized query + time saved

---

## SQL OPTIMIZATION SHOWCASE

This section is specifically designed to demonstrate deep SQL knowledge to Snowflake and Databricks interviewers.

### Challenge 1: Naive vs. Optimized Experiment Metrics Query
```sql
-- NAIVE: Full table scan, recomputes everything
-- Runtime on 10M events: ~45 seconds

SELECT
    variant,
    AVG(revenue) AS mean_revenue,
    STDDEV(revenue) AS std_revenue,
    COUNT(*) AS n
FROM raw.events e
JOIN raw.assignments a ON e.user_id = a.user_id
WHERE a.experiment_id = 'exp_001'
GROUP BY variant;

-- OPTIMIZED: Partition pruning + pre-aggregated mart
-- Runtime on 10M events: ~0.8 seconds

SELECT
    variant,
    AVG(revenue) AS mean_revenue,
    STDDEV(revenue) AS std_revenue,
    COUNT(*) AS n
FROM marts.experiment_metrics   -- Pre-computed by dbt, indexed on experiment_id
WHERE experiment_id = 'exp_001'
GROUP BY variant;

-- Document: 56x speedup, how dbt incremental models enable this
```

### Challenge 2: Session Reconstruction with Window Functions
```sql
-- Reconstruct sessions using 30-minute inactivity rule
-- No session_id in raw events — must be derived

WITH event_gaps AS (
    SELECT
        user_id,
        timestamp,
        event_type,
        -- Time since last event for this user
        LAG(timestamp) OVER (
            PARTITION BY user_id
            ORDER BY timestamp
        ) AS prev_timestamp,
        EXTRACT(EPOCH FROM (
            timestamp - LAG(timestamp) OVER (
                PARTITION BY user_id ORDER BY timestamp
            )
        )) / 60 AS minutes_since_last_event
    FROM stg_events
),

session_starts AS (
    SELECT
        user_id,
        timestamp,
        event_type,
        -- New session if gap > 30 min or first event ever
        CASE
            WHEN minutes_since_last_event > 30
              OR minutes_since_last_event IS NULL
            THEN 1
            ELSE 0
        END AS is_session_start
    FROM event_gaps
),

session_ids AS (
    SELECT
        user_id,
        timestamp,
        event_type,
        -- Cumulative sum of session starts = session number per user
        SUM(is_session_start) OVER (
            PARTITION BY user_id
            ORDER BY timestamp
            ROWS UNBOUNDED PRECEDING
        ) AS session_number
    FROM session_starts
)

SELECT
    user_id,
    -- Deterministic session_id from user + session number
    MD5(user_id::TEXT || session_number::TEXT) AS session_id,
    session_number,
    MIN(timestamp) AS session_start,
    MAX(timestamp) AS session_end,
    COUNT(*) AS event_count
FROM session_ids
GROUP BY user_id, session_number
```

### Challenge 3: Funnel Analysis with Ordered Window Functions
```sql
-- Per-user conversion funnel, respecting event order
-- Cannot use simple COUNT — must validate ordering

WITH ordered_events AS (
    SELECT
        user_id,
        experiment_id,
        variant,
        event_type,
        timestamp,
        ROW_NUMBER() OVER (
            PARTITION BY user_id, experiment_id, event_type
            ORDER BY timestamp
        ) AS event_rank
    FROM int_experiment_users
),

funnel_steps AS (
    SELECT
        user_id,
        experiment_id,
        variant,
        MAX(CASE WHEN event_type = 'pageview'    THEN 1 ELSE 0 END) AS reached_pageview,
        MAX(CASE WHEN event_type = 'click'       THEN 1 ELSE 0 END) AS reached_click,
        MAX(CASE WHEN event_type = 'add_to_cart' THEN 1 ELSE 0 END) AS reached_cart,
        MAX(CASE WHEN event_type = 'purchase'    THEN 1 ELSE 0 END) AS reached_purchase
    FROM ordered_events
    WHERE event_rank = 1   -- First occurrence of each step only
    GROUP BY user_id, experiment_id, variant
)

SELECT
    experiment_id,
    variant,
    COUNT(*) AS total_users,
    SUM(reached_pageview)  AS step_1_pageview,
    SUM(reached_click)     AS step_2_click,
    SUM(reached_cart)      AS step_3_cart,
    SUM(reached_purchase)  AS step_4_purchase,
    -- Conversion rates at each step
    ROUND(SUM(reached_click)::NUMERIC    / NULLIF(SUM(reached_pageview), 0), 4) AS pageview_to_click,
    ROUND(SUM(reached_cart)::NUMERIC     / NULLIF(SUM(reached_click), 0), 4)    AS click_to_cart,
    ROUND(SUM(reached_purchase)::NUMERIC / NULLIF(SUM(reached_cart), 0), 4)     AS cart_to_purchase
FROM funnel_steps
GROUP BY experiment_id, variant
```

---

## ENGINEERING DECISIONS TO DOCUMENT (ADRs)

1. **Why Welch's t-test over Student's t-test** — unequal variance assumption is almost always violated in real experiment data; Welch's is strictly safer with minimal power cost
2. **Why CUPED over just collecting more data** — variance reduction is free; collecting more data costs time and money; CUPED is the correct engineering answer
3. **Why delta method for ratio metrics** — naive t-test on ratios (clicks/pageviews per user) produces wrong standard errors; delta method is the statistically correct approach
4. **Why sequential testing over fixed-horizon** — fixed-horizon tests require committing to a sample size upfront; sequential testing enables early stopping while controlling Type I error
5. **Why dbt over raw SQL scripts** — modularity, testing, lineage, incremental models, documentation; raw scripts don't scale past 3 people
6. **Why DuckDB for local dev** — zero infrastructure, columnar, fast, SQL-compatible; Snowflake for scale demo; same dbt models run on both
7. **SRM as a hard block** — any experiment with SRM must be invalidated; document why (pipeline bug contaminates results) and how to debug common SRM causes

---

## RESUME BULLETS (XYZ FORMULA)

**Project Heading:**
`ExperimentIQ — A/B Testing & Causal Inference Platform | dbt · DuckDB · Kafka · FastAPI · React`

**Bullets:**
- Engineered an end-to-end experimentation platform processing **10M+ simulated user events** through a Kafka → DuckDB pipeline with a dbt transformation layer (12 models, 3 tiers), reducing experiment metric computation time from **~45s to ~0.8s** via incremental models and partition-aware mart design.
- Implemented CUPED variance reduction (Deng et al., 2013) achieving **30–45% variance reduction** on revenue metrics, equivalent to running experiments 1.4x longer at no additional cost — matching the approach used at Airbnb, Netflix, and Booking.com.
- Built sequential testing engine using O'Brien-Fleming alpha spending and always-valid p-values (mSPRT), enabling safe interim looks with **controlled Type I error at α=0.05** — eliminating the peeking problem that inflates false positive rates to ~30% in naive implementations.
- Developed causal inference layer implementing Difference-in-Differences and Propensity Score Matching (DoWhy + EconML) for non-randomized settings, with parallel trends validation and covariate balance diagnostics surfaced on a dedicated React panel.
- Designed SQL optimization showcase demonstrating **56x query speedup** on funnel analysis via window functions, incremental dbt models, and partition pruning — with query execution plan comparisons documented for Snowflake and DuckDB engines.

---

## FOLDER STRUCTURE

```
experimentiq/
├── simulator/
│   ├── ecommerce_simulator.py    # User behavior simulation
│   ├── kafka_producer.py         # Publishes events to Kafka
│   └── user_profiles.py          # Stable user behavioral profiles
├── assignment_service/
│   ├── main.py                   # FastAPI assignment microservice
│   ├── hasher.py                 # Consistent hashing for assignment
│   ├── eligibility.py            # Experiment eligibility rules
│   └── models.py                 # Pydantic models
├── warehouse/
│   ├── dbt_project/
│   │   ├── models/
│   │   │   ├── staging/          # stg_events, stg_assignments
│   │   │   ├── intermediate/     # int_sessions, int_funnel
│   │   │   └── marts/            # experiment_metrics, srm_check
│   │   ├── tests/                # dbt data tests
│   │   ├── macros/               # Reusable SQL macros
│   │   └── dbt_project.yml
│   └── schema.sql                # Raw layer DDL
├── stats_engine/
│   ├── power.py                  # Power analysis + sample size
│   ├── hypothesis.py             # T-test, Mann-Whitney, delta method
│   ├── cuped.py                  # CUPED variance reduction
│   ├── sequential.py             # O'Brien-Fleming, mSPRT
│   ├── multiple_testing.py       # Bonferroni, BH correction
│   ├── srm.py                    # Sample ratio mismatch detection
│   ├── novelty.py                # Novelty effect detection
│   └── causal/
│       ├── did.py                # Difference-in-Differences
│       └── psm.py                # Propensity Score Matching
├── api/
│   ├── main.py                   # FastAPI app
│   ├── routers/
│   │   ├── experiments.py        # Experiment CRUD
│   │   ├── results.py            # Metrics + significance
│   │   └── health.py             # SRM + pipeline health
│   ├── ws/
│   │   └── live_metrics.py       # WebSocket live updates
│   └── db.py                     # DuckDB + PostgreSQL connections
├── dashboard/
│   ├── src/
│   │   ├── components/
│   │   │   ├── ExperimentBuilder.tsx
│   │   │   ├── LiveResults.tsx
│   │   │   ├── Diagnostics.tsx
│   │   │   ├── CausalInference.tsx
│   │   │   └── SQLExplorer.tsx
│   │   ├── hooks/
│   │   │   └── useWebSocket.ts
│   │   └── store/
│   │       └── experimentStore.ts
│   └── package.json
├── docs/
│   ├── ADR-001-welch-ttest.md
│   ├── ADR-002-cuped.md
│   ├── ADR-003-delta-method.md
│   ├── ADR-004-sequential-testing.md
│   ├── ADR-005-dbt.md
│   ├── ADR-006-duckdb.md
│   ├── ADR-007-srm-hard-block.md
│   └── architecture.png
├── tests/
│   ├── test_power.py
│   ├── test_cuped.py
│   ├── test_sequential.py
│   ├── test_srm.py
│   └── test_did.py
├── docker-compose.yml
├── Makefile
├── requirements.txt
└── README.md
```

---

## MAKEFILE COMMANDS

```makefile
make up              # Start Kafka, PostgreSQL, DuckDB containers
make simulate        # Start event simulator at 10K events/sec
make dbt-run         # Run all dbt models
make dbt-test        # Run all dbt data quality tests
make dbt-docs        # Generate + serve dbt documentation
make api             # Start FastAPI backend
make dashboard       # Start React dashboard
make run-experiment  # Create + start a demo experiment
make results         # Print experiment results to terminal
make sql-benchmark   # Run SQL optimization benchmark, print speedup table
make test            # Run all statistical unit tests
make down            # Tear down all containers
```

---

## README STRUCTURE

1. **One-liner** — what ExperimentIQ does
2. **Architecture diagram** — rendered from ASCII above
3. **Statistical methods** — table of all 8 methods with one-line descriptions
4. **SQL optimization results** — before/after query times table
5. **CUPED results** — variance reduction achieved on demo experiment
6. **Quick start** — `make up` → `make simulate` → `make run-experiment` → open dashboard
7. **Project structure** — folder tree
8. **ADR links** — all 7 documented
9. **References** — Deng et al. 2013 (CUPED), Johari et al. 2015 (always-valid p-values)

---

## WHAT MAKES THIS SENIOR-LEVEL

A junior project runs a t-test and displays p < 0.05. This project demonstrates:

- **CUPED** — most candidates don't know this exists; it's what Airbnb and Netflix actually use
- **Sequential testing** — understanding that peeking inflates Type I error shows statistical maturity
- **Delta method for ratios** — knowing when a t-test is wrong is more impressive than knowing how to run one
- **SRM as a hard block** — understanding pipeline correctness as a prerequisite to statistical validity
- **dbt transformation layer** — production data engineering, not just pandas scripts
- **SQL optimization story** — 56x speedup with documented execution plans speaks directly to Snowflake/Databricks interviews
- **Causal inference** — DiD and PSM show you can handle the messy real world where randomization isn't possible
- **ADR documentation** — every statistical decision justified with academic references

---

## STRETCH GOALS

1. **Bayesian A/B testing** — implement Beta-Binomial conjugate model for conversion rate experiments; compare frequentist vs. Bayesian conclusions on same data
2. **Synthetic control method** — more robust than DiD when parallel trends assumption is violated; used at Google and Facebook for policy impact measurement
3. **Interference detection** — network effects where treatment users affect control users (e.g., social features); implement cluster-based randomization
4. **Snowflake deployment** — migrate DuckDB warehouse to Snowflake free trial; demonstrate same dbt models running at actual scale with Snowflake-specific optimizations (clustering keys, materialized views)
5. **Experiment registry API** — expose experiment definitions via a versioned API so downstream teams can query which experiments are running and who is assigned

---

*Built by Vatsal Patel | github.com/vatsalp2008/ExperimentIQ*
