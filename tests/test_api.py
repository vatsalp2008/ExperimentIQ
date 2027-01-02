"""API tests via FastAPI TestClient, against the temporary warehouse from conftest."""
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

import db
from assignment_service.hasher import bucket
from stats_engine.sequential import obrien_fleming_boundary


@pytest.fixture(scope="session")
def client(warehouse):
    from api.main import app

    return TestClient(app)


def test_root(client):
    r = client.get("/")
    assert r.status_code == 200
    assert r.json()["service"] == "ExperimentIQ"


@pytest.mark.parametrize("origin, welcome", [
    (None, True), ("http://localhost:5173", True), ("http://127.0.0.1:4180", True),
    ("https://localhost.example.com", False), ("http://localhost:5173.example.com", False), ("null", False),
])
def test_other_websites_can_change_and_read_nothing(client, warehouse_copy, origin, welcome):
    """A browser sends an upload to any address without asking first."""
    headers = {"Origin": origin} if origin else {}
    upload = {"events": ("e.csv", "user,event,time,group\nx,view,2026-06-01,A\ny,view,2026-06-01,B\n")}
    options = {"options": '{"existing": "replace"}', "dry_run": "true"}
    answers = [client.post("/experiments/exp_001/import", files=upload, data=options, headers=headers),
               client.post("/experiments/exp_001/start", headers=headers),
               client.get("/experiments", headers=headers)]
    assert [a.status_code for a in answers] == [200 if welcome else 403] * 3
    try:
        with client.websocket_connect("/ws/experiments/exp_001/live", headers=headers) as ws:
            assert welcome and ws.receive_json()
    except WebSocketDisconnect as e:
        assert not welcome and e.code == 1008


def test_health(client):
    r = client.get("/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["warehouse_ready"] is True
    age = datetime.now(timezone.utc) - datetime.fromisoformat(body["built_at"])
    assert timedelta(0) < age < timedelta(hours=1)


def test_health_without_results(client, warehouse_copy):
    with db.write_conn() as con:
        con.execute("drop table raw.last_build")            # a warehouse from before there was one
    assert client.get("/health").json() == {"status": "ok", "warehouse_ready": True, "built_at": None}
    warehouse_copy.unlink()
    assert client.get("/health").json() == {"status": "ok", "warehouse_ready": False, "built_at": None}


def test_list_and_get_experiment(client):
    r = client.get("/experiments")
    assert r.status_code == 200
    ids = [e["experiment_id"] for e in r.json()]
    assert "exp_001" in ids

    r = client.get("/experiments/exp_001")
    assert r.status_code == 200
    assert r.json()["experiment_id"] == "exp_001"

    assert client.get("/experiments/does_not_exist").status_code == 404


def test_create_and_transition_experiment(client):
    eid = f"test_{uuid.uuid4().hex[:8]}"
    r = client.post("/experiments", json={"experiment_id": eid, "name": "T", "traffic_split": 0.5})
    assert r.status_code == 201
    assert r.json()["status"] == "draft"

    # Duplicate create -> 409.
    assert client.post("/experiments", json={"experiment_id": eid, "name": "T"}).status_code == 409

    r = client.post(f"/experiments/{eid}/start")
    assert r.status_code == 200
    assert r.json()["status"] == "running"

    assert client.post(f"/experiments/{eid}/bogus").status_code == 400


def test_every_lifecycle_change_is_in_the_version_history(client):
    """Regression: created experiments had no history, and start/stop left no trace."""
    eid = f"test_{uuid.uuid4().hex[:8]}"
    client.post("/experiments", json={"experiment_id": eid, "name": "T", "traffic_split": 0.3})
    for action in ("start", "start", "stop", "archive"):   # the repeat changes nothing
        assert client.post(f"/experiments/{eid}/{action}").status_code == 200

    history = client.get(f"/registry/experiments/{eid}/versions").json()
    assert [v["version"] for v in history] == [1, 2, 3, 4]
    # Archiving a test says nothing about whether it won, so it is not "shipped".
    assert [v["status"] for v in history] == ["draft", "running", "stopped", "archived"]
    assert all(v["traffic_split"] == 0.3 for v in history)

    current = next(
        e for e in client.get("/registry/experiments").json() if e["experiment_id"] == eid
    )
    assert current["version"] == 4 and current["status"] == "archived"


@pytest.mark.parametrize("split", [0, 1, 1.5, -0.2])
def test_a_split_that_leaves_an_arm_empty_is_rejected(client, split):
    r = client.post("/experiments", json={"experiment_id": "x", "name": "T", "traffic_split": split})
    assert r.status_code == 422


def test_only_metrics_the_platform_can_test_are_accepted(client):
    known = {m["name"] for m in client.get("/meta/metrics").json()}
    assert {"purchase_rate", "revenue", "ctr"} <= known

    for bad in ({"primary_metric": "vibes"}, {"guardrail_metrics": ["ctr", "vibes"]}):
        r = client.post("/experiments", json={"experiment_id": "x", "name": "T", **bad})
        assert r.status_code == 422 and "unknown metric" in r.text
        assert client.post(
            "/registry/experiments/exp_001/versions", json=bad
        ).status_code == 422
    assert client.get("/experiments/x").status_code == 404


def test_a_failed_publish_changes_nothing(client):
    before = client.get("/experiments/exp_001").json()
    assert client.post(
        "/registry/experiments/exp_001/versions", json={"status": "on fire"}
    ).status_code == 422
    assert client.get("/experiments/exp_001").json() == before


def test_targeting_rules_are_part_of_every_version(client):
    eid = f"test_{uuid.uuid4().hex[:8]}"
    rules = {"countries": ["us", "CA"], "devices": None, "max_account_age_days": 0}
    created = client.post("/experiments", json={"experiment_id": eid, "name": "T", "targeting": rules})
    assert created.status_code == 201
    assert created.json()["targeting"] == {**rules, "countries": ["CA", "US"]}

    versions = f"/registry/experiments/{eid}/versions"
    same = {"countries": ["CA", "US", "US"], "max_account_age_days": 0}
    assert client.post(versions, json={"targeting": same}).status_code == 409   # nothing new
    assert client.post(versions, json={"traffic_split": 0.3}).status_code == 201
    assert client.post(versions, json={"targeting": {}}).status_code == 201     # everybody
    everybody = {"countries": None, "devices": None, "max_account_age_days": None}
    assert [v["targeting"] for v in client.get(versions).json()] == [
        created.json()["targeting"]] * 2 + [everybody]
    assert client.get(f"/experiments/{eid}").json()["targeting"] == everybody
    # An experiment that never had rules has nothing to remove.
    demo = "/registry/experiments/exp_001/versions"
    assert client.post(demo, json={"targeting": {}}).status_code == 409


def test_rules_that_make_no_sense_are_refused(client):
    for bad, why in (({"countries": ["USA"]}, "is no country code"), ({"country": ["US"]}, "Extra")):
        for url in ("/experiments", "/registry/experiments/exp_001/versions"):
            r = client.post(url, json={"experiment_id": "x", "name": "T", "targeting": bad})
            assert r.status_code == 422 and why in r.text
    assert client.get("/experiments/x").status_code == 404


def test_results(client):
    r = client.get("/results/exp_001")
    assert r.status_code == 200
    body = r.json()
    assert body["n_control"] > 0 and body["n_treatment"] > 0
    assert not body["srm"]["is_srm"]
    # The demo's own primary metric comes first, then its guardrails, then the rest.
    assert [(m["name"], m["role"]) for m in body["metrics"]] == [
        ("purchase_rate", "primary"),
        ("ctr", "guardrail"), ("revenue", "guardrail"),
        ("error_rate", "guardrail"), ("load_time_p95", "guardrail"),
        ("conversion_rate", "secondary"), ("pageviews_per_session", "secondary"),
        ("session_duration", "secondary"), ("load_time_p50", "secondary"),
    ]
    assert body["without_data"] == []
    p95 = body["metrics"][4]
    assert (p95["unit"], p95["decimals"], p95["lower_is_better"]) == ("ms", 0, True)
    assert p95["test"]["method"] == "quantile_test" and 2_000 < p95["baseline"] < 3_500
    # Revenue effect is real in the simulator.
    revenue = body["metrics"][2]
    assert revenue["test"]["estimate"] > 0
    assert revenue["cuped"]["variance_reduction_pct"] > 0
    # Bayesian view agrees treatment is better on the conversion metric.
    assert body["bayesian"]["prob_treatment_better"] > 0.5

    assert client.get("/results/nope").status_code == 404


def test_srm_health(client):
    r = client.get("/health/srm/exp_001")
    assert r.status_code == 200
    assert r.json()["is_srm"] is False


def test_late_arrivals_add_up_to_what_was_loaded(client):
    body = client.get("/health/late/exp_001").json()
    with db.read_conn() as con:       # straight from the raw events: no bots, no copies
        expected = con.execute(
            "select variant, count(distinct event_id), "
            "count(distinct event_id) filter (where received_at > ts + interval 24 hour) "
            "from raw.events join raw.assignments using (user_id) "
            "where not is_bot group by 1 order by 1"
        ).fetchall()
    assert [(g["variant"], g["total_events"], g["late_events"]) for g in body["groups"]] == expected
    assert all(0.02 < g["late_rate"] < 0.04 for g in body["groups"])       # simulated: 3%
    assert 48 < body["slowest_hours"] <= 72                                # up to three days

    assert len(body["days"]) == 2 * 21
    for group in body["groups"]:
        days = [d for d in body["days"] if d["variant"] == group["variant"]]
        assert sum(d["late_events"] for d in days) == group["late_events"]
    assert client.get("/health/late/nope").status_code == 404


def test_power_endpoint(client):
    r = client.get("/meta/power", params={"baseline_rate": 0.05, "mde": 0.01})
    assert r.status_code == 200
    body = r.json()
    assert body["n_per_variant"] > 0
    assert body["total_n"] == 2 * body["n_per_variant"]
    # Invalid input -> 422.
    assert client.get("/meta/power", params={"baseline_rate": 1.5, "mde": 0.01}).status_code == 422


def test_timeseries_endpoint(client):
    r = client.get("/experiments/exp_001/timeseries")
    assert r.status_code == 200
    pts = r.json()
    assert len(pts) > 0
    assert {p["variant"] for p in pts} <= {"control", "treatment"}
    assert all(p[m["name"]] is not None for p in pts for m in client.get("/meta/metrics").json())


def test_causal_endpoint(client):
    r = client.get("/causal/exp_001")
    assert r.status_code == 200
    body = r.json()
    assert "att" in body["did"]
    # DiD recovers the simulated +5; the two naive comparisons are far off.
    scenario = body["did_scenario"]
    assert scenario["ci_lower"] < scenario["true_effect"] < scenario["ci_upper"]
    assert abs(scenario["att"] - scenario["true_effect"]) < 1
    # Its interval is clustered by store. Without that it would be 1.81 wide.
    assert scenario["ci_upper"] - scenario["ci_lower"] == pytest.approx(1.47, abs=0.05)
    assert scenario["after_vs_before"] > 8 and scenario["region_vs_region"] > 11
    assert scenario["parallel_trends_p"] > 0.05
    after = [w["gap"] for w in scenario["weeks"] if w["period"] >= scenario["launch_week"]]
    assert len(after) == 8 and sum(after) / 8 == pytest.approx(scenario["att"])
    # PSM recovers the injected +8 effect (naive is biased high).
    assert abs(body["psm"]["att"] - 8.0) < 1.0
    assert body["psm"]["naive_estimate"] > body["psm"]["att"]
    # Synthetic control recovers its injected +7 effect with a good pre-period fit.
    sc = body["synthetic_control"]
    assert abs(sc["att"] - sc["true_effect"]) < 1.5
    assert sc["pre_rmse"] < 2.0
    assert len(sc["treated"]) == len(sc["synthetic"]) == len(sc["weeks"])


def test_interference_endpoint(client):
    r = client.get("/interference")
    assert r.status_code == 200
    body = r.json()
    # Cluster scenario: naive test rejects, cluster test does not; clustering present.
    assert body["cluster"]["naive_p_value"] < 0.05
    assert body["cluster"]["cluster_p_value"] > 0.05
    assert body["cluster"]["design_effect"] > 1
    # Spillover detected with points for plotting.
    assert body["spillover"]["is_present"] is True
    assert len(body["spillover"]["points"]) > 0


def test_query_endpoint(client):
    r = client.post("/query", json={"sql": "select variant, count(*) n from experiment_metrics group by 1 order by 1"})
    assert r.status_code == 200
    body = r.json()
    assert body["columns"] == ["variant", "n"]
    assert body["row_count"] == 2
    assert not body["truncated"]
    long = client.post("/query", json={"sql": "select * from raw.events"}).json()
    assert long["row_count"] == len(long["rows"]) == 1000 and long["truncated"]


@pytest.mark.parametrize("sql", [
    "-- a comment first\nselect 1 as x",
    "select 1 as x -- and last",
    "select ';' as x;",
    "from range(3)",
    "show tables",
    "summarize experiment_metrics",
    "explain select 1",
    "pragma table_info('experiment_metrics')",
])
def test_harmless_queries_are_not_refused(client, sql):
    """Regression: only the first word counted, and any semicolon was one too many."""
    r = client.post("/query", json={"sql": sql})
    assert r.status_code == 200 and r.json()["rows"]


@pytest.mark.parametrize("path", ["/query", "/query/explain"])
@pytest.mark.parametrize("sql, status, reason", [
    ("drop table experiment_metrics", 422, "read-only"),
    ("with x as (select 1) insert into raw.events select * from x", 422, "read-only"),
    ("select 1; select 2", 422, "exactly one"),
    ("-- nothing here", 422, "exactly one"),
    ("selec 1", 400, "selec"),              # DuckDB says where the typo is
    ("select nope from raw.events", 400, "nope"),
])
def test_a_refused_query_says_why(client, path, sql, status, reason):
    r = client.post(path, json={"sql": sql})
    assert r.status_code == status and reason in r.json()["detail"]


def test_queries_cannot_leave_the_warehouse(client, tmp_path):
    """Regression: a read-only database still lets SQL read and write other files."""
    secret, target = tmp_path / "secret.txt", tmp_path / "written.csv"
    secret.write_text("not for the dashboard")
    for path, sql in (
        ("/query", f"select * from read_text('{secret}')"),
        ("/query", f"explain analyze copy (select 1) to '{target}'"),
        ("/query/explain", f"select * from read_text('{secret}')"),
    ):
        r = client.post(path, json={"sql": sql})
        assert r.status_code == 400 and "disabled by configuration" in r.json()["detail"]
    assert not target.exists()


def test_explain_endpoint(client):
    sql = "-- who bought?\nselect count(*) from raw.events where event_type = 'purchase'"
    body = client.post("/query/explain", json={"sql": sql}).json()
    [[purchases]] = client.post("/query", json={"sql": sql}).json()["rows"]
    [[events]] = client.post("/query", json={"sql": "select count(*) from raw.events"}).json()["rows"]
    scan = body["steps"][-1]
    assert body["total_ms"] > 0
    assert scan["name"] == "SEQ_SCAN" and scan["detail"].startswith("raw.events")
    assert (scan["rows"], scan["rows_read"]) == (purchases, events)

    r = client.post("/query/explain", json={"sql": "values (1)"})
    assert r.status_code == 422 and "no plan" in r.json()["detail"]


def test_benchmark_endpoint(client):
    body = client.get("/benchmark/exp_001").json()
    assert body["rows_match"] and body["raw_ms"] > body["mart_ms"] > 0
    # Its queries are meant to be opened in the SQL Explorer.
    raw, mart = (
        client.post("/query", json={"sql": body[key]}).json() for key in ("raw_sql", "mart_sql")
    )
    assert raw["row_count"] == mart["row_count"] == 2 and raw["columns"] == mart["columns"]
    assert client.get("/benchmark/nope").status_code == 404


def test_registry_list_and_versions(client):
    r = client.get("/registry/experiments")
    assert r.status_code == 200
    exps = r.json()
    assert any(e["experiment_id"] == "exp_001" for e in exps)
    assert all(e["version"] >= 1 and e["config_hash"] for e in exps)

    # status filter
    running = client.get("/registry/experiments", params={"status": "running"}).json()
    assert all(e["status"] == "running" for e in running)

    hist = client.get("/registry/experiments/exp_001/versions")
    assert hist.status_code == 200
    assert hist.json()[0]["version"] == 1


def test_registry_publish_new_version(client):
    # State-robust (the warehouse persists across runs): adapt to current config.
    s0 = client.get("/experiments/exp_001").json()["traffic_split"]
    new_split = 0.3 if abs(s0 - 0.3) > 1e-9 else 0.35
    n_versions = len(client.get("/registry/experiments/exp_001/versions").json())

    # An unchanged publish is a no-op (409).
    assert client.post("/registry/experiments/exp_001/versions", json={}).status_code == 409

    # Changing the traffic split creates the next version and moves the pointer.
    r = client.post("/registry/experiments/exp_001/versions", json={"traffic_split": new_split})
    assert r.status_code == 201
    assert r.json()["version"] == n_versions + 1
    assert abs(r.json()["traffic_split"] - new_split) < 1e-9
    assert abs(client.get("/experiments/exp_001").json()["traffic_split"] - new_split) < 1e-9
    # Restore the original split.
    client.post("/registry/experiments/exp_001/versions", json={"traffic_split": s0})


def test_assignment_lookup_is_deterministic(client):
    a = client.get("/assign/exp_001/user_0000042")
    assert a.status_code == 200
    body = a.json()
    assert body["variant"] in ("control", "treatment")
    assert 0.0 <= body["bucket"] < 1.0
    # Same user+experiment always maps to the same variant.
    assert client.get("/assign/exp_001/user_0000042").json()["variant"] == body["variant"]
    assert client.get("/assign/nope/u1").status_code == 404


def test_user_assignments_across_running_experiments(client):
    r = client.get("/users/user_0000042/assignments")
    assert r.status_code == 200
    body = r.json()
    assert body["user_id"] == "user_0000042"
    assert any(a["experiment_id"] == "exp_001" for a in body["assignments"])


def test_the_lookup_says_what_an_assigned_user_really_got(client, warehouse_copy):
    """Regression: it always computed the variant from the current split, and so named
    the wrong group for everybody the split had moved since."""
    with db.read_conn() as con:
        users = [u for (u,) in con.execute("select user_id from raw.assignments").fetchall()]
    moved = next(u for u in users if 0.3 <= bucket("exp_001", u) < 0.5)
    newcomer = next(u for u in map("new_{}".format, range(99)) if 0.3 <= bucket("exp_001", u) < 0.5)
    r = client.post("/registry/experiments/exp_001/versions", json={"traffic_split": 0.3})
    assert r.status_code == 201

    assigned, not_yet = (client.get(f"/assign/exp_001/{u}").json() for u in (moved, newcomer))
    assert assigned["variant"] == "treatment" and assigned["assigned_at"] == "2026-06-01T00:00:00"
    assert not_yet["variant"] == "control" and not_yet["assigned_at"] is None
    assert assigned in client.get(f"/users/{moved}/assignments").json()["assignments"]


def test_the_lookup_says_who_could_take_part(client, warehouse_copy):
    """Somebody new gets the group the hash would pick, but only if the rules let them in."""
    with db.write_conn() as con:
        con.execute("insert into raw.user_covariates by name select unnest(['ann', 'bob']) as "
                    "user_id, unnest(['US', 'FR']) as country, 'mobile' as device_type")
    rules = {"countries": ["US"], "devices": ["mobile"]}
    client.post("/experiments", json={"experiment_id": "us_only", "name": "T", "targeting": rules})
    ann, bob, unknown = (client.get(f"/assign/us_only/{u}").json() for u in ("ann", "bob", "carl"))
    assert (ann["eligible"], ann["because"]) == (True, {"country": "US", "device_type": "mobile"})
    assert (bob["eligible"], bob["because"], bob["variant"]) == (False, {"country": "FR"}, None)
    assert (unknown["eligible"], unknown["because"]) == (None, {"country": None, "device_type": None})
    assert ann["variant"] and unknown["variant"] and not ann["assigned_at"]
    # Who has a group already is in, whatever the rules say today.
    client.post("/registry/experiments/exp_001/versions", json={"targeting": {"countries": ["JP"]}})
    assigned = client.get("/assign/exp_001/user_0000042").json()
    assert assigned["eligible"] is True and assigned["because"] == {"all_users": True}
    assert assigned["variant"] and assigned["assigned_at"]


def test_live_metrics_ws(client):
    with client.websocket_connect("/ws/experiments/exp_001/live?delay_ms=0") as ws:
        ticks = []
        while (frame := ws.receive_json())["type"] == "tick":
            ticks.append(frame)
        assert frame == {"type": "complete"}
    assert [t["day"] for t in ticks] == list(range(1, 22))
    # Regression: the stream always showed conversion. It now ends where the results do.
    primary = client.get("/results/exp_001").json()["metrics"][0]["test"]
    for field in ("estimate", "ci_lower", "ci_upper", "p_value"):
        assert ticks[-1][field] == pytest.approx(primary[field])


def test_live_metrics_ws_says_why_there_is_nothing(client):
    with client.websocket_connect("/ws/experiments/nope/live") as ws:
        assert ws.receive_json() == {"type": "error", "detail": "unknown experiment 'nope'"}


def test_sequential_endpoint(client):
    body = client.get("/results/exp_001/sequential").json()
    results = client.get("/results/exp_001").json()
    assert body["metric"] == results["metrics"][0]["name"]
    assert [look["day"] for look in body["looks"]] == [4, 8, 13, 17, 21]
    assert tuple(look["boundary"] for look in body["looks"]) \
        == obrien_fleming_boundary(5).nominal_p_boundaries
    last = body["days"][-1]
    assert last["day"] == 21 and last["date"] == "2026-06-21"
    assert last["n_users"] == results["n_control"] + results["n_treatment"]
    assert last["p_value"] == pytest.approx(results["metrics"][0]["test"]["p_value"])
    assert last["always_valid_p"] == pytest.approx(results["always_valid_p"])
    for look in body["looks"]:
        day = next(d for d in body["days"] if d["day"] == look["day"])
        assert look["p_value"] == day["p_value"]
        assert look["crossed"] == (look["p_value"] < look["boundary"])

    assert client.get("/results/nope/sequential").status_code == 404
