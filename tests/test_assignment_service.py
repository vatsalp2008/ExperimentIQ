"""The assignment service: one answer per user, and it stays.

Needs Postgres and Redis, both started by `make up`.
"""
import random
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timezone

import duckdb
import psycopg
import pytest
import redis
from fastapi.testclient import TestClient
from typer.testing import CliRunner

import cli
import db
from assignment_service import log as log_module
from assignment_service import main, settings, sync
from assignment_service.hasher import assign_variant, bucket
from assignment_service.log import AssignmentLog, LogUnavailable
from config import POSTGRES_URL

NOTHING_THERE = "127.0.0.1:1"
EVERYBODY = {"all_users": True}


@pytest.fixture
def api(warehouse_copy):
    from api.main import app

    return TestClient(app)


@pytest.fixture
def service(postgres, redis_server, warehouse_copy):
    with TestClient(main.app) as client:
        yield client


def _start_experiment(api, **fields):
    """A running 50/50 experiment with an id of its own, so that nobody else has its
    settings in the cache."""
    eid = f"assign_{uuid.uuid4().hex[:8]}"
    r = api.post("/experiments", json={"experiment_id": eid, "name": "T", **fields})
    assert r.status_code == 201, r.text
    assert api.post(f"/experiments/{eid}/start").status_code == 200
    return eid


@pytest.fixture
def experiment(api):
    return _start_experiment(api)


@pytest.fixture
def new_in_the_us(api):
    """An experiment for US users whose account is at most a week old."""
    return _start_experiment(api, targeting={"countries": ["US"], "max_account_age_days": 7})


def _ask(service, experiment_id, user_id, **attributes):
    return service.post(
        "/assignments", json={"experiment_id": experiment_id, "user_id": user_id, **attributes}
    )


def _end_pause(experiment_id):
    """Nothing is cached in the seconds after a change. Don't wait for them to pass."""
    settings._redis.delete(settings._key(experiment_id))


# --- One answer per user ------------------------------------------------------
def test_the_first_answer_is_kept(service, experiment):
    first, again = (_ask(service, experiment, "alice") for _ in range(2))
    assert (first.status_code, again.status_code) == (201, 200)
    assert first.json()["variant"] == assign_variant(experiment, "alice", 0.5)
    assert first.json()["eligible"] is True and first.json()["eligibility"] == EVERYBODY
    assert again.json() == first.json()
    assert service.get(f"/assignments/{experiment}/alice").json() == first.json()
    assert service.get(f"/assignments/{experiment}/bob").status_code == 404


def test_a_new_split_moves_nobody(service, api, experiment):
    _end_pause(experiment)
    users = [f"user_{i}" for i in range(60)]
    before = {u: _ask(service, experiment, u).json()["variant"] for u in users}
    r = api.post(f"/registry/experiments/{experiment}/versions", json={"traffic_split": 0.3})
    assert r.status_code == 201
    assert {u: _ask(service, experiment, u).json()["variant"] for u in users} == before
    # The hash alone would have moved these users to the other group.
    assert [u for u in users if assign_variant(experiment, u, 0.3) != before[u]]
    # The new split counts for new users, and at once: the cached settings are gone.
    newcomer = next(u for u in map("new_{}".format, range(99)) if 0.3 <= bucket(experiment, u) < 0.5)
    assert _ask(service, experiment, newcomer).json()["variant"] == "control"


def test_simultaneous_requests_get_the_same_answer(service, experiment, monkeypatch):
    n = 30
    everyone_has_looked = threading.Barrier(n)
    find = AssignmentLog.find

    def find_together(log, *user):
        found = find(log, *user)
        if found is None:           # nobody inserts before all have seen that it is free
            everyone_has_looked.wait(timeout=10)
        return found

    monkeypatch.setattr(AssignmentLog, "find", find_together)
    with ThreadPoolExecutor(n) as pool:
        answers = list(pool.map(lambda _: _ask(service, experiment, "alice"), range(n)))
    assert sorted(a.status_code for a in answers) == [200] * (n - 1) + [201]
    assert len({a.text for a in answers}) == 1
    with AssignmentLog() as log:
        assert len(log.all()) == 1


def test_the_slower_of_two_requests_gets_the_answer_of_the_faster(postgres):
    with AssignmentLog() as log, AssignmentLog() as other:
        other.assign("exp", "alice", traffic_split=1.0, eligibility={"country": "US"})
        assignment, is_new = log.assign("exp", "alice", traffic_split=0.0, eligibility=EVERYBODY)
    assert assignment.variant == "treatment" and not is_new
    assert assignment.eligibility == {"country": "US"}


def test_the_database_refuses_a_second_group(postgres):
    with AssignmentLog():
        pass                        # creates the table
    with psycopg.connect(POSTGRES_URL) as con, pytest.raises(psycopg.errors.UniqueViolation):
        for variant in ("control", "treatment"):
            con.execute(
                "insert into assignments (experiment_id, user_id, variant) values ('e', 'u', %s)",
                [variant],
            )


def test_only_a_running_experiment_takes_users(service, api, experiment):
    assert _ask(service, "nope", "alice").status_code == 404
    _end_pause(experiment)
    assert _ask(service, experiment, "alice").status_code == 201
    api.post(f"/experiments/{experiment}/stop")
    for user in ("alice", "bob"):
        r = _ask(service, experiment, user)
        assert r.status_code == 409 and "stopped" in r.json()["detail"]
    assert service.get(f"/assignments/{experiment}/alice").status_code == 200    # on record
    assert service.get(f"/assignments/{experiment}/bob").status_code == 404


@pytest.mark.parametrize("bad_id", ["", "x" * 129, "zero\x00byte", "line\nbreak"])
def test_ids_the_log_cannot_store_are_refused(service, experiment, bad_id):
    assert _ask(service, experiment, bad_id).status_code == 422


# --- Targeting rules ----------------------------------------------------------
def test_somebody_outside_the_rules_gets_no_group_and_is_not_stored(service, new_in_the_us):
    inside = _ask(service, new_in_the_us, "alice", country="us", account_age_days=7)
    assert inside.status_code == 201 and inside.json()["eligible"] is True
    assert inside.json()["eligibility"] == {"country": "US", "account_age_days": 7}

    outside = _ask(service, new_in_the_us, "bob", country="FR", account_age_days=7)
    assert outside.status_code == 200
    assert outside.json() == {
        "experiment_id": new_in_the_us, "user_id": "bob", "eligible": False, "variant": None,
        "assigned_at": None, "eligibility": {"country": "FR"},
    }
    assert service.get(f"/assignments/{new_in_the_us}/bob").status_code == 404
    with AssignmentLog() as log:
        assert [a.user_id for a in log.all()] == ["alice"]


def test_an_attribute_that_is_missing_is_named(service, new_in_the_us):
    """Saying "not eligible" would hide the mistake, and nobody would ever take part."""
    for attributes, missing in (({}, "country, account_age_days"), ({"country": "US"}, "account_age_days")):
        r = _ask(service, new_in_the_us, "alice", **attributes)
        assert r.status_code == 422
        assert r.json()["detail"] == f"this experiment's targeting rules also need: {missing}"
    assert _ask(service, new_in_the_us, "alice", country="US", account_age_days=-1).status_code == 422
    assert service.get(f"/assignments/{new_in_the_us}/alice").status_code == 404


def test_whoever_has_a_group_keeps_it(service, api, new_in_the_us):
    """Also once their account is older, they have moved, or the rules have changed."""
    _end_pause(new_in_the_us)
    first = _ask(service, new_in_the_us, "alice", country="US", account_age_days=7).json()
    for attributes in ({"country": "US", "account_age_days": 8}, {"country": "FR"}, {}):
        assert _ask(service, new_in_the_us, "alice", **attributes).json() == first

    versions = f"/registry/experiments/{new_in_the_us}/versions"
    assert api.post(versions, json={"targeting": {"countries": ["FR"]}}).status_code == 201
    assert _ask(service, new_in_the_us, "alice", country="US").json() == first
    # For everybody new, the new rules count at once: the cached ones are gone.
    assert _ask(service, new_in_the_us, "bob", country="US").json()["eligible"] is False
    assert _ask(service, new_in_the_us, "bob", country="FR").status_code == 201
    assert api.post(versions, json={"targeting": {}}).status_code == 201
    assert _ask(service, new_in_the_us, "carol").json()["eligibility"] == EVERYBODY


def test_many_requests_at_once_store_nobody_outside_the_rules(service, new_in_the_us):
    countries = {f"user_{i}": "US" if i % 3 else "FR" for i in range(60)}
    requests = 4 * list(countries)
    random.Random(1).shuffle(requests)
    with ThreadPoolExecutor(20) as pool:
        answers = list(pool.map(
            lambda u: _ask(service, new_in_the_us, u, country=countries[u], account_age_days=0),
            requests,
        ))
    inside = {u for u, country in countries.items() if country == "US"}
    assert sorted(a.status_code for a in answers) == [200] * 200 + [201] * 40
    assert {a.json()["user_id"] for a in answers if a.json()["eligible"]} == inside
    with AssignmentLog() as log:
        stored = {a.user_id: a.variant for a in log.all()}
    assert set(stored) == inside
    assert all(a.json()["variant"] == stored.get(a.json()["user_id"]) for a in answers)


def test_a_log_from_before_there_were_rules_goes_on(postgres):
    with psycopg.connect(POSTGRES_URL) as con:
        con.execute(
            "create table assignments (assignment_id uuid not null default gen_random_uuid(), "
            "experiment_id text not null, user_id text not null, variant text not null, "
            "assigned_at timestamptz not null default now(), primary key (experiment_id, user_id))"
        )
        con.execute("insert into assignments (experiment_id, user_id, variant) "
                    "values ('exp', 'alice', 'control')")
    with AssignmentLog() as log:
        assert log.find("exp", "alice").eligibility == EVERYBODY
        assert log.assign("exp", "bob", 0.5, {"country": "US"})[0].eligibility == {"country": "US"}


def test_a_log_from_before_it_went_to_kafka_is_sent_as_a_whole(postgres):
    with AssignmentLog() as log:
        log.assign("exp", "alice", 0.5, EVERYBODY)
    with psycopg.connect(POSTGRES_URL) as con:
        con.execute("alter table assignments drop column published_at")
    with AssignmentLog() as log:
        assert log.count_unpublished() == 1


def test_a_warehouse_from_before_there_were_rules_is_explained(service, experiment, warehouse_copy):
    with duckdb.connect(str(warehouse_copy)) as con:
        con.execute("alter table raw.experiments drop column targeting")
    r = _ask(service, experiment, "alice")
    assert r.status_code == 503 and "make dbt-build" in r.json()["detail"]


# --- Settings in Redis --------------------------------------------------------
def test_assigning_goes_on_while_the_warehouse_is_away(service, experiment, monkeypatch, tmp_path):
    _end_pause(experiment)
    assert _ask(service, experiment, "alice").status_code == 201
    assert 0 < settings._redis.ttl(settings._key(experiment)) <= 60     # but not for ever
    monkeypatch.setattr(db, "DUCKDB_PATH", tmp_path / "gone.duckdb")
    assert _ask(service, experiment, "bob").status_code == 201
    assert _ask(service, "not_cached", "bob").status_code == 503


def test_a_slow_request_cannot_bring_old_settings_back(redis_server, api, experiment, monkeypatch):
    _end_pause(experiment)
    read_conn = settings.read_conn

    @contextmanager
    def overtaken():                # stopped just after this request has read "running"
        with read_conn() as con:
            yield con
        assert api.post(f"/experiments/{experiment}/stop").status_code == 200

    with monkeypatch.context() as m:
        m.setattr(settings, "read_conn", overtaken)
        assert settings.get(experiment).status == "running"
    assert settings.get(experiment).status == "stopped"


# --- Without the services -----------------------------------------------------
def test_without_redis_it_works_as_before(service, api, experiment, monkeypatch):
    health = {"status": "ok", "postgres": True, "redis": True, "kafka": False, "unpublished": 0}
    assert service.get("/health").json() == health
    monkeypatch.setattr(settings, "_redis", redis.Redis.from_url(f"redis://{NOTHING_THERE}"))
    assert service.get("/health").json() == health | {"redis": False}
    assert _ask(service, experiment, "alice").status_code == 201
    assert api.post(f"/experiments/{experiment}/stop").status_code == 200
    assert _ask(service, experiment, "bob").status_code == 409


def test_without_postgres_nobody_is_assigned(service, experiment, monkeypatch):
    monkeypatch.setattr(main.app.state, "log", AssignmentLog(f"postgresql://{NOTHING_THERE}/none"))
    r = _ask(service, experiment, "alice")
    assert r.status_code == 503 and "make up" in r.json()["detail"]
    health = service.get("/health").json()
    assert health["postgres"] is False and health["unpublished"] is None


def test_it_recovers_when_postgres_was_restarted(service, experiment):
    assert _ask(service, experiment, "alice").status_code == 201
    with psycopg.connect(POSTGRES_URL) as con:
        con.execute(
            "select pg_terminate_backend(pid) from pg_stat_activity "
            "where datname = current_database() and pid <> pg_backend_pid()"
        )
    assert 200 in [_ask(service, experiment, "alice").status_code for _ in range(5)]


def test_starting_without_postgres_says_what_to_do(monkeypatch):
    monkeypatch.setattr(log_module, "_START_TIMEOUT_S", 0.2)
    nowhere = f"postgresql://{NOTHING_THERE}/none"
    with pytest.raises(LogUnavailable, match="make up"):
        AssignmentLog(nowhere).__enter__()
    monkeypatch.setattr(sync, "AssignmentLog", lambda: AssignmentLog(nowhere))
    result = CliRunner().invoke(cli.app, ["sync-assignments"])
    assert result.exit_code == 1 and "make up" in result.output


# --- Into the warehouse -------------------------------------------------------
def test_copying_needs_a_warehouse(postgres, monkeypatch, tmp_path):
    monkeypatch.setattr(db, "DUCKDB_PATH", tmp_path / "none.duckdb")
    result = CliRunner().invoke(cli.app, ["sync-assignments"])
    assert result.exit_code == 1 and "make demo" in result.output


def test_the_log_reaches_the_warehouse_exactly_once(service, api, experiment):
    assert sync.copy_to_warehouse() == 0            # nobody has been assigned yet
    answers = [_ask(service, experiment, u).json() for u in ("alice", "bob")]
    with AssignmentLog() as log:
        log.assign("deleted_experiment", "alice", 0.5, EVERYBODY)
    assert sync.copy_to_warehouse() == 2
    answers.append(_ask(service, experiment, "carol").json())
    result = CliRunner().invoke(cli.app, ["sync-assignments"])
    assert result.exit_code == 0 and "Copied 1 new" in result.output
    assert sync.copy_to_warehouse() == 0

    with db.read_conn() as con:
        rows = con.execute(
            "select user_id, variant, assigned_at, eligibility->>'all_users' "
            "from raw.assignments where experiment_id = ? order by user_id", [experiment],
        ).fetchall()
    utc = [datetime.fromisoformat(a["assigned_at"]).astimezone(timezone.utc) for a in answers]
    assert rows == [
        (a["user_id"], a["variant"], t.replace(tzinfo=None), "true")
        for a, t in zip(answers, utc, strict=True)
    ]
    assert api.get(f"/experiments/{experiment}").json()["assigned_users"] == 3


def test_why_somebody_takes_part_reaches_the_warehouse(service, api, new_in_the_us):
    _ask(service, new_in_the_us, "alice", country="US", account_age_days=3)
    assert sync.copy_to_warehouse() == 1
    found = api.get(f"/assign/{new_in_the_us}/alice").json()
    assert found["eligible"] is True and found["assigned_at"] is not None
    assert found["because"] == {"country": "US", "account_age_days": 3}
