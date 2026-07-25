# ADR-009: Bayesian A/B testing alongside the frequentist engine

**Status:** Accepted

## Context
The platform's primary readout is frequentist (Welch, delta method, sequential).
Frequentist p-values answer "could this data arise if there were no effect?" —
but stakeholders actually ask "what is the probability treatment is better, and
what do I lose if I ship the wrong arm?" Those are Bayesian questions.

## Decision
Add a **Beta-Binomial conjugate** Bayesian model for the conversion metric
(`stats_engine/bayesian.py`), computed on the *same* data as the frequentist
tests and surfaced side-by-side in the API, CLI, and dashboard.

## Rationale
- **Direct probability statements.** `P(treatment > control)` and a credible
  interval are what decision-makers want; a frequentist CI/p-value does not
  provide them (a 95% CI is not "95% probability the effect is in here").
- **Decision-theoretic stopping.** Expected loss — `E[(rate_other − rate_this)]⁺`
  — quantifies the risk of shipping each arm. You ship when the expected loss of
  doing so is below a small tolerance, a rule that degrades gracefully under
  peeking (unlike a naive fixed-horizon p-value).
- **Conjugacy = boring and exact.** The Beta prior is conjugate to the Binomial,
  so each posterior is a Beta in closed form; only the cross-arm comparison needs
  Monte Carlo, and that is validated against numerical integration in tests
  (`tests/test_bayesian.py`).

## Consequences
- Not a free lunch: Bayesian conclusions depend on the prior (default uniform
  `Beta(1,1)`); we state it explicitly rather than hide it.
- Frequentist and Bayesian usually agree here — the value is showing *both* and
  making the interpretation gap explicit, not claiming one is "correct".
- Monte-Carlo P(better) is seeded for reproducibility; posterior means are
  reported analytically (no MC error).
