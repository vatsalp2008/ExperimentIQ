# ADR-010: Synthetic Control alongside Difference-in-Differences

**Status:** Accepted

## Context
DiD estimates a causal effect for a single treated unit by comparing its
before/after change to a control's, but it stands or falls on **parallel
trends** — the assumption that, absent treatment, the treated and control units
would have moved together. With one treated market (a country, a store) and a
handful of candidate controls, no single control usually has a matching trend.

## Decision
Add the **Synthetic Control Method** (`stats_engine/causal/synthetic_control.py`),
which builds a bespoke control as a convex combination of donor units, with
weights fit to match the treated unit's *pre-intervention* trajectory.

## Rationale
- **Weakens the parallel-trends dependence.** Instead of hoping a control has the
  right trend, SC *constructs* one whose pre-period tracks the treated unit; the
  post-period gap is the effect.
- **No extrapolation.** Weights are non-negative and sum to 1 (convex), so the
  synthetic unit stays inside the donor pool's support.
- **Built-in credibility check.** A low pre-period RMSE means the synthetic twin
  is trustworthy; a high one is a visible warning not to believe the estimate.
- **Verifiable.** Tested to recover a known injected effect and to beat DiD in a
  scenario with deliberately divergent trends (`tests/test_synthetic_control.py`).

## Consequences
- Needs several donor units with a decent pre-period; not applicable to the
  two-arm RCT directly, so the dashboard demonstrates it on a labelled
  multi-market scenario (as with PSM).
- Weights are fit by constrained least squares (SLSQP: `w ≥ 0`, `Σw = 1`); the
  classic Abadie estimator also weights pre-period predictors, which we omit for
  simplicity — the vanilla trajectory-matching version is enough to make the
  point and stays transparent.
