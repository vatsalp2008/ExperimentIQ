"""SRM chi-square validated against scipy; behaviour checks on the hard block."""
import numpy as np
from scipy.stats import chisquare

from stats_engine import srm


def test_chi2_matches_scipy():
    control_n, treatment_n = 5200, 4800
    total = control_n + treatment_n
    res = srm.check(control_n, treatment_n, expected_split=0.5)
    ref_chi2, ref_p = chisquare(
        [control_n, treatment_n], [total * 0.5, total * 0.5]
    )
    assert abs(res.chi2_stat - ref_chi2) < 1e-9
    assert abs(res.p_value - ref_p) < 1e-9


def test_balanced_split_passes():
    res = srm.check(10000, 10000, expected_split=0.5)
    assert not res.is_srm
    assert res.p_value > 0.01


def test_clear_mismatch_flags_srm():
    # 55/45 on 100k users is a glaring pipeline problem.
    res = srm.check(55000, 45000, expected_split=0.5)
    assert res.is_srm
    assert res.p_value < 0.01


def test_uneven_configured_split_respected():
    # Configured 70/30; observed matches -> no SRM.
    res = srm.check(control_n=3000, treatment_n=7000, expected_split=0.7)
    assert not res.is_srm
