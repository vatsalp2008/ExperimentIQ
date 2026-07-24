"""Causal inference for non-randomized settings (DiD, PSM).

Implemented directly on statsmodels + scikit-learn rather than DoWhy/EconML: the
methods are transparent enough that a thin, readable implementation is more
valuable (and more interview-legible) than a black-box call, and it avoids the
heavy dependency (see ADR-008).
"""
