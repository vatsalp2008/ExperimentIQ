# ADR-001: Welch's t-test over Student's t-test

**Status:** Accepted

## Context
Comparing a metric mean between control and treatment requires a two-sample
t-test. Student's t-test assumes equal variance in both arms; Welch's does not.

## Decision
Use **Welch's t-test** everywhere (`stats_engine/hypothesis.py::t_test`,
`scipy.stats.ttest_ind(equal_var=False)`).

## Rationale
- Real experiment arms rarely have equal variance: the treatment often changes
  the spread of the metric, not just its mean (e.g. a feature that helps some
  users and annoys others increases variance).
- When variances *are* equal, Welch's costs almost no power — its degrees of
  freedom approach Student's. So it is strictly the safer default.
- Using Student's when the equal-variance assumption is violated gives an
  incorrect (often anti-conservative) p-value.

## Consequences
Slightly non-integer degrees of freedom (Welch–Satterthwaite). No practical
downside. Validated against scipy in `tests/test_hypothesis.py`.
