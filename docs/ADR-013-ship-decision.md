# ADR-013: One ship decision, with reasons

**Status:** Accepted

## Context
The API and the CLI each had their own copy of the "safe to ship" rule: no SRM,
a significant revenue test, and no novelty. That rule had four problems.
- **It ignored direction.** A change that significantly *lowered* revenue passed.
- **It assumed a 50/50 split.** SRM was always tested against 50%, so a correctly
  run 30/70 experiment was blocked as broken.
- **It claimed a power check that did not exist.** The dashboard said "powered"
  was required, but nothing computed it.
- **Its novelty check fired on noise.** Comparing the first week's effect with the
  later effect, with no significance test, flags "novelty" about 35% of the time
  at demo size when the effect never changed.

## Decision
One function, `stats_engine/decision.py::decide`, returns a verdict and every
check behind it. The first check that settles the question wins:

| Order | Condition | Verdict |
|---|---|---|
| 1 | Traffic split is wrong (SRM, ADR-007) | `invalid` |
| 2 | Primary metric is significantly worse | `do_not_ship` |
| 3 | Too few users for the minimum effect | `keep_running` |
| 4 | No significant gain | `do_not_ship` |
| 5 | The gain is still fading (novelty) | `keep_running` |
| 6 | None of the above | `ship` |

## Rationale
- **Harm comes before sample size.** Waiting for more data is the wrong response
  to a change that is already hurting users.
- **"Enough users" refers to a planned effect.** Each experiment has a
  `min_effect`, the smallest relative change worth detecting (10% by default).
  Power is computed for that, from the standard error of the estimate. Computing
  it for the *observed* effect would only restate the p-value.
- **Novelty has to be real to block.** The drop must be at least 1.3× *and*
  significant in a one-sided Welch test on the daily effects. In simulation this
  cuts false alarms from 35% to about 5%. A drop that is large but not significant
  is shown as `possible` and does not block.
- **A verdict without reasons is hard to trust.** Each check carries the numbers it
  used, and the CLI and dashboard print them.

## Consequences
- Detecting a fading effect needs a large experiment. With the simulator's default
  fade, the check finds it about 14% of the time at 20,000 users and 84% at
  600,000. Below that, `possible` is the honest answer.
- The p-value in the verdict is a fixed-horizon one, which is only valid once the
  planned size is reached. Rule 3 enforces that. For earlier looks, use the
  sequential boundaries (ADR-004).
- The demo experiment now reads `keep_running` because it is too small, not
  because novelty was "detected".
