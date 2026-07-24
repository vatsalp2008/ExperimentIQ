# ADR-002: CUPED for variance reduction over collecting more data

**Status:** Accepted

## Context
Under-powered experiments waste time. The two ways to gain power are (a) collect
more data (longer experiment) or (b) reduce the metric's variance.

## Decision
Implement **CUPED** (Deng et al., 2013) using a pre-experiment covariate
(`stats_engine/cuped.py`). Adjust the metric as `Y - θ(X - E[X])` with
`θ = Cov(Y,X)/Var(X)`, estimated on pooled data.

## Rationale
- Variance reduction is *free*: it needs no extra users or days.
- Collecting more data costs calendar time and opportunity cost; CUPED is the
  correct engineering answer when a predictive pre-period covariate exists.
- Used in production at Airbnb, Netflix, Booking.com, Microsoft.
- θ and E[X] are estimated on pooled arms so the adjustment cannot bias the
  treatment-effect estimate; only its variance shrinks.

## Consequences
Requires a pre-experiment covariate correlated with the outcome. On the demo
data (`pre_exp_revenue` vs in-experiment revenue, ρ≈0.45) CUPED delivers ~20%
variance reduction. Reduction scales with ρ² — a stronger covariate yields more.
Verified unbiased + variance-reducing in `tests/test_cuped.py`.
