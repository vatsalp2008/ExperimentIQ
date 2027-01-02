"""Our matching (stats_engine/causal/psm.py) against DoWhy and EconML.

DoWhy matches as well. EconML does something else: it models the outcome and who takes part,
and is right if one of the two models is. The data is simulated, so the truth is known too.

    make causal-check
"""
import numpy as np
import pandas as pd
import pytest
from dowhy import CausalModel
from econml.dr import LinearDRLearner
from sklearn.linear_model import LinearRegression, LogisticRegression
from sklearn.preprocessing import StandardScaler

from stats_engine.causal.psm import PSMResult, propensity_score_matching

pytestmark = pytest.mark.filterwarnings("ignore")       # of the libraries, about each other

CASES = ["as in the dashboard", "the effect differs", "strong selection", "not linear"]


def _adoption(case: str, n: int = 5_000) -> tuple[pd.DataFrame, float]:
    """Users who chose a feature themselves, and its true effect on those who did."""
    rng = np.random.default_rng(3)
    x1, x2 = rng.normal(0, 1, n), rng.normal(0, 1, n)
    likely = (0.8 * x1 + 0.5 * x2) * (2 if case == "strong selection" else 1)
    treated = rng.random(n) < 1 / (1 + np.exp(-likely))
    # The more likely somebody is to choose it, the more it helps. So the effect on those who
    # did is larger than the one on everybody.
    effect = 8 + 2 * x1 if case == "the effect differs" else np.full(n, 8.0)
    before = 2 * x1 * np.abs(x1) + np.exp(x2 / 2) if case == "not linear" else 2 * x1 + x2
    users = pd.DataFrame({
        "treated": treated, "x1": x1, "x2": x2,
        "y": before + effect * treated + rng.normal(0, 3, n),
    })
    return users, float(effect[treated].mean())


@pytest.fixture(scope="module", params=CASES)
def case(request) -> tuple[pd.DataFrame, float, PSMResult]:
    users, truth = _adoption(request.param)
    return users, truth, propensity_score_matching(users, "treated", ["x1", "x2"], "y")


def _dowhy(users: pd.DataFrame, **options):
    model = CausalModel(users, treatment="treated", outcome="y", common_causes=["x1", "x2"])
    return model.estimate_effect(
        model.identify_effect(proceed_when_unidentifiable=True),
        method_name="backdoor.propensity_score_matching", target_units="att", **options,
    )


def test_all_of_them_find_the_true_effect(case):
    users, truth, ours = case
    assert ours.ci_lower < truth < ours.ci_upper
    assert abs(_dowhy(users).value - truth) < 2 * ours.att_std_err


def test_dowhy_gets_the_same_effect_from_the_same_scores(case):
    users, _, ours = case
    x = StandardScaler().fit_transform(users[["x1", "x2"]])
    score = LogisticRegression(max_iter=1000).fit(x, users.treated).decision_function(x)
    assert _dowhy(users.assign(propensity_score=score)).value == pytest.approx(ours.att, rel=1e-9)


def test_dowhy_gets_nearly_the_same_effect_from_its_own_scores(case):
    users, _, ours = case
    assert abs(_dowhy(users).value - ours.att) < ours.att_std_err / 2


def test_dowhys_bootstrap_confirms_the_standard_error(case):
    """It repeats the matching with users drawn at random, and looks how much the effect varies."""
    users, _, ours = case
    np.random.seed(0)
    estimate = _dowhy(users, method_params={"num_simulations": 300})
    assert ours.att_std_err == pytest.approx(float(estimate.get_standard_error()), rel=0.15)


def test_econml_gets_the_same_effect_in_another_way(case):
    users, truth, ours = case
    x = users[["x1", "x2"]].to_numpy()
    learner = LinearDRLearner(
        model_propensity=LogisticRegression(), model_regression=LinearRegression(), random_state=0)
    learner.fit(users.y, users.treated.astype(int), X=x)
    theirs = learner.ate_inference(X=x[users.treated])      # averaged over those who chose it
    effect, std_err = float(theirs.mean_point), float(theirs.stderr_mean)
    assert abs(effect - ours.att) < np.hypot(std_err, ours.att_std_err)
    assert abs(effect - truth) < 2 * std_err
