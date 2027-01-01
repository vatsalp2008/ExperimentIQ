# ADR-004: Sequential testing over fixed-horizon testing

**Status:** Accepted

## Context
Stakeholders want to check experiment results early and stop as soon as there is
a winner. Naively peeking at a fixed-horizon p-value and stopping when p < 0.05
inflates the true Type I error, because each look is another chance to cross the
threshold.

How much, measured on this project's own data: the demo experiment's users over 21
days, with the two groups reshuffled at random 4,000 times so that there is no effect.

| Rule | Finds a false win in |
|---|---|
| Stop on the first day with p < 0.05 | 23.4% |
| Five planned looks, O'Brien-Fleming | 4.3% |
| Stop when the always-valid p-value < 0.05 | 1.6% |
| One test at the end | 4.4% |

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
- The looks are fixed when the experiment is planned: five, spread evenly over its
  length. Spreading them over the data collected so far would move them every day,
  which is peeking again.

## Consequences
The mSPRT p-value is deliberately more conservative than a fixed-horizon p-value
— that is the price of being allowed to peek. Its mixing prior (`rho`) should be
tuned to the plausible effect scale.
