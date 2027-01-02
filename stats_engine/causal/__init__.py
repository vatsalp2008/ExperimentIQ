"""Causal inference for non-randomized settings (DiD, PSM).

Implemented directly on statsmodels + scikit-learn: the methods are transparent enough
that a thin, readable implementation is more valuable than a black-box call. DoWhy and
EconML check the matching in an environment of their own (causal_check/, see ADR-008).
"""
