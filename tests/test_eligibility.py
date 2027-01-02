"""Targeting rules: who can take part, and why."""
import pytest
from pydantic import ValidationError

from assignment_service.eligibility import Targeting, UserAttributes
from registry import config_hash
from simulator.user_profiles import COUNTRIES, generate_users

NORTH_AMERICA = Targeting(countries=["US", "CA"], devices=["mobile"], max_account_age_days=30)


@pytest.mark.parametrize("user, eligible, because", [
    # All rules fit: the answer names everything that was checked.
    ({"country": "us ", "device_type": "Mobile", "account_age_days": 30}, True,
     {"country": "US", "device_type": "mobile", "account_age_days": 30}),
    # One rule is broken: only that one is named, also if something else is unknown.
    ({"country": "US", "device_type": "mobile", "account_age_days": 31}, False,
     {"account_age_days": 31}),
    ({"country": "FR"}, False, {"country": "FR"}),
    # It depends on what is unknown. That is not the same as "not eligible".
    ({"country": "US"}, None, {"device_type": None, "account_age_days": None}),
    ({}, None, {"country": None, "device_type": None, "account_age_days": None}),
])
def test_all_rules_have_to_fit(user, eligible, because):
    check = NORTH_AMERICA.evaluate(UserAttributes(**user))
    assert (check.eligible, check.because) == (eligible, because)


def test_without_rules_everybody_can_take_part():
    check = Targeting().evaluate(UserAttributes())
    assert (check.eligible, check.because) == (True, {"all_users": True})


def test_age_zero_means_new_users_only():
    new_users = Targeting(max_account_age_days=0)
    assert [new_users.evaluate(UserAttributes(account_age_days=d)).eligible for d in (0, 1)] == [
        True, False]


@pytest.mark.parametrize("rules, why", [
    ({"country": ["US"]}, "Extra inputs"),              # misspelled: it is "countries"
    ({"countries": ["USA"]}, "'USA' is no country code"),
    ({"countries": []}, "at least 1 item"),             # nobody, or no rule at all?
    ({"devices": ["phone"]}, "'mobile', 'desktop' or 'tablet'"),
    ({"max_account_age_days": -1}, "greater than or equal to 0"),
])
def test_a_rule_that_makes_no_sense_is_refused(rules, why):
    """Ignoring it would let everybody in, or nobody."""
    with pytest.raises(ValidationError, match=why):
        Targeting(**rules)


def test_the_same_rules_always_look_the_same():
    """They are part of what the version history compares."""
    untidy = Targeting(countries=["us", "CA", "US"], devices=["tablet", "mobile"])
    assert untidy.to_json() == '{"countries": ["CA", "US"], "devices": ["mobile", "tablet"]}'
    assert Targeting.from_json(untidy.to_json()) == untidy
    assert Targeting().to_json() is None and Targeting.from_json(None) == Targeting()


def test_an_experiment_without_rules_keeps_its_hash():
    """Otherwise every experiment from before there were rules would get a new version."""
    config = ("Recommendation engine v2", "More purchases", "purchase_rate", ["revenue", "ctr"],
              0.5, 0.1, "running")
    assert config_hash(*config) == "a13ed3adf193ac72be0646660d8e11ab"
    assert config_hash(*config, NORTH_AMERICA.to_json()) != config_hash(*config)


def test_generated_users_all_satisfy_the_rules():
    users = generate_users(5_000, targeting=NORTH_AMERICA)
    assert set(users.device_type) == {"mobile"} and users.account_age_days.max() == 30
    # As common as among everybody: 35% of all users are in the US, and 8% in Canada.
    assert (users.country == "US").mean() == pytest.approx(0.35 / 0.43, abs=0.02)
    assert set(users.country) == {"US", "CA"}

    assert "JP" not in COUNTRIES        # we know no share, but the experiment needs users
    assert set(generate_users(100, targeting=Targeting(countries=["JP"])).country) == {"JP"}
    everybody = generate_users(5_000)
    assert set(everybody.country) == set(COUNTRIES) and everybody.account_age_days.max() > 700
