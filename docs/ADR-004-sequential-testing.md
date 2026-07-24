# ADR-004: Sequential testing over fixed-horizon testing

**Status:** Accepted

## Context
Stakeholders want to check experiment results early and stop as soon as there is
a winner. Naively peeking at a fixed-horizon p-value and stopping when p < 0.05
inflates the true Type I error toward ~30%, because each look is another chance
to cross the threshold.

## Decision
Provide group-sequential boundaries (**O'Brien-Fleming**, **Pocock**) and an
**mSPRT always-valid p-value** (`stats_engine/sequential.py`).

## Rationale
- Fixed-horizon tests require committing to a sample size up front and forbid
  early stopping; that is operationally unrealistic.
- O'Brien-Fleming spends almost no alpha early (very strict) and nearly the full
  nominal alpha at the final look — you rarely stop on noise but pay little at
  the end.
- The mSPRT p-value is valid at *any* sample size, so continuous monitoring is
  safe.
- Boundaries are computed exactly from the joint normal distribution of the
  interim z-statistics and then **verified by Monte-Carlo simulation** to control
  the family-wise error at α (`tests/test_sequential.py`).

## Consequences
The mSPRT p-value is deliberately more conservative than a fixed-horizon p-value
— that is the price of being allowed to peek. Its mixing prior (`rho`) should be
tuned to the plausible effect scale.
