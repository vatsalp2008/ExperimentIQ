# ADR-003: Delta method for ratio metrics

**Status:** Accepted

## Context
Ratio metrics like CTR = clicks / pageviews are computed across users. The
metric of interest is `sum(clicks) / sum(pageviews)`, i.e. a ratio of means, not
the mean of per-user ratios.

## Decision
Use the **delta method** for ratio metrics
(`stats_engine/hypothesis.py::delta_method_ratio`).

## Rationale
- Running a t-test on per-user ratios (clicks_i / pageviews_i) is wrong: it
  weights a user with 1 pageview the same as one with 1,000, and its variance
  ignores the correlation between numerator and denominator.
- The delta method gives the correct variance of a ratio of means:
  `Var(R) = (1/(n·μ_denom²))·(Var(num) − 2R·Cov(num,denom) + R²·Var(denom))`.
- This is what Airbnb and Netflix actually use for ratio metrics.

## Consequences
Correct standard errors and confidence intervals for CTR / purchase-rate style
metrics. Validated for both power (detects a true 0.10→0.12 lift) and calibration
(≈5% false-positive rate under the null) in `tests/test_hypothesis.py`.
