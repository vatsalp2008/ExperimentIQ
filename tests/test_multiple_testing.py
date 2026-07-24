"""Multiple-testing correction validated against statsmodels."""
import numpy as np
from statsmodels.stats.multitest import multipletests

from stats_engine import multiple_testing as mt

P_VALUES = [0.001, 0.008, 0.02, 0.04, 0.06, 0.2, 0.5, 0.9]


def test_bonferroni_matches_statsmodels():
    reject_sm, padj_sm, _, _ = multipletests(P_VALUES, alpha=0.05, method="bonferroni")
    res = mt.bonferroni(P_VALUES, 0.05)
    assert res.reject == list(reject_sm)
    assert np.allclose(res.adjusted_p_values, padj_sm)


def test_holm_matches_statsmodels():
    reject_sm, padj_sm, _, _ = multipletests(P_VALUES, alpha=0.05, method="holm")
    res = mt.holm(P_VALUES, 0.05)
    assert res.reject == list(reject_sm)
    assert np.allclose(res.adjusted_p_values, padj_sm)


def test_bh_matches_statsmodels():
    reject_sm, padj_sm, _, _ = multipletests(P_VALUES, alpha=0.05, method="fdr_bh")
    res = mt.benjamini_hochberg(P_VALUES, 0.05)
    assert res.reject == list(reject_sm)
    assert np.allclose(res.adjusted_p_values, padj_sm)


def test_bonferroni_more_conservative_than_bh():
    bonf = mt.bonferroni(P_VALUES, 0.05)
    bh = mt.benjamini_hochberg(P_VALUES, 0.05)
    # BH rejects at least as many as Bonferroni.
    assert sum(bh.reject) >= sum(bonf.reject)
