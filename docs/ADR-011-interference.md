# ADR-011: Interference handling — cluster randomization + spillover detection

**Status:** Accepted

## Context
All the frequentist and Bayesian machinery assumes **SUTVA**: one user's
treatment does not affect another user's outcome. Social and marketplace features
violate this — a treated user invites, messages, or outbids a control user, so
the control arm is contaminated and the measured effect is biased (usually toward
zero for positive network effects, sometimes away from it).

## Decision
Add an interference module (`stats_engine/interference.py`) with two capabilities:
1. **Cluster randomization + cluster-level analysis** — assign whole clusters to
   one arm, and analyse at the cluster level.
2. **Spillover detection** — test whether control users' outcomes depend on their
   exposure to treated peers.

## Rationale
- **Containment.** Randomizing clusters (communities, cities, households) keeps
  spillover inside an arm instead of leaking across arms.
- **Honest inference.** Cluster-randomized data must be analysed at the cluster
  level: within-cluster outcomes are correlated (ICC), so an individual-level test
  underestimates the standard error. The variance inflation is the design effect
  DEFF = 1 + (m̄ − 1)·ICC. We demonstrate — and test — that the naive test's
  false-positive rate blows past 5% while the cluster-level test stays calibrated.
- **Direct evidence.** Regressing control outcomes on treated-peer exposure gives
  a concrete, interpretable interference signal (a non-zero slope) rather than an
  abstract assumption.

## Consequences
- The demo runs on labelled synthetic scenarios (the two-arm RCT is not
  cluster-randomized), consistent with how PSM and Synthetic Control are shown.
- This is detection and correct analysis, not a full interference-*adjusted*
  estimator (e.g. exposure-mapping causal estimands); that is a larger effort and
  is out of scope for the stretch goal.
