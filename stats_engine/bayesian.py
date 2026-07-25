"""Bayesian A/B testing for conversion metrics (Beta-Binomial conjugate model).

A frequentist test answers "could this data arise if there were no effect?" (the
p-value). A Bayesian test answers the question stakeholders actually ask: "what is
the probability treatment is better, and how much do I stand to lose if I ship the
wrong arm?" Both are computed here on the *same* conversion data so their
conclusions can be compared directly (see ADR-009).

Model: conversions are Binomial; the Beta prior is conjugate, so each arm's
posterior over its true rate is

    p ~ Beta(prior_alpha + successes, prior_beta + failures)

From posterior samples of (p_treatment - p_control) we report:

* **P(treatment > control)** — the probability treatment is the better arm.
* **95% credible interval** on the absolute lift — a *direct* probability
  statement about the effect (unlike a frequentist CI).
* **Expected loss** of shipping each arm — E[rate of the other arm − this arm]⁺,
  the decision-theoretic "risk". You ship when the expected loss of doing so is
  below a small threshold of acceptable risk, which is a peeking-robust stopping
  rule (no fixed horizon required).

The default prior Beta(1, 1) is uniform (maximally uncredulous); Beta(0.5, 0.5)
(Jeffreys) is also common.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass
class BayesianResult:
    model: str
    prob_treatment_better: float
    expected_control_rate: float
    expected_treatment_rate: float
    expected_absolute_lift: float
    ci_lower: float
    ci_upper: float
    expected_loss_treatment: float
    expected_loss_control: float
    prior_alpha: float
    prior_beta: float


def beta_binomial(
    control_successes: int,
    control_n: int,
    treatment_successes: int,
    treatment_n: int,
    prior_alpha: float = 1.0,
    prior_beta: float = 1.0,
    cred_mass: float = 0.95,
    n_samples: int = 200_000,
    seed: int = 0,
) -> BayesianResult:
    """Posterior comparison of two conversion rates under a Beta-Binomial model."""
    if control_n <= 0 or treatment_n <= 0:
        raise ValueError("both arms need at least one observation")
    for s, n in ((control_successes, control_n), (treatment_successes, treatment_n)):
        if not 0 <= s <= n:
            raise ValueError("successes must be within [0, n]")

    rng = np.random.default_rng(seed)
    # Posterior for each arm: Beta(prior + successes, prior + failures).
    post_c = rng.beta(prior_alpha + control_successes,
                      prior_beta + control_n - control_successes, n_samples)
    post_t = rng.beta(prior_alpha + treatment_successes,
                      prior_beta + treatment_n - treatment_successes, n_samples)

    diff = post_t - post_c
    prob_better = float(np.mean(post_t > post_c))

    lo = (1 - cred_mass) / 2
    ci_lower, ci_upper = np.quantile(diff, [lo, 1 - lo])

    # Expected loss (decision-theoretic risk) of shipping each arm.
    expected_loss_treatment = float(np.mean(np.maximum(post_c - post_t, 0.0)))
    expected_loss_control = float(np.mean(np.maximum(post_t - post_c, 0.0)))

    # Posterior means are analytic (no MC error): (alpha+s)/(alpha+beta+n).
    mean_c = (prior_alpha + control_successes) / (prior_alpha + prior_beta + control_n)
    mean_t = (prior_alpha + treatment_successes) / (prior_alpha + prior_beta + treatment_n)

    return BayesianResult(
        model="beta_binomial",
        prob_treatment_better=prob_better,
        expected_control_rate=float(mean_c),
        expected_treatment_rate=float(mean_t),
        expected_absolute_lift=float(mean_t - mean_c),
        ci_lower=float(ci_lower),
        ci_upper=float(ci_upper),
        expected_loss_treatment=expected_loss_treatment,
        expected_loss_control=expected_loss_control,
        prior_alpha=prior_alpha,
        prior_beta=prior_beta,
    )
