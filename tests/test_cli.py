"""The CLI readout runs end to end and shows what the analysis decided. If a step is
missing, it says which one."""
from contextlib import contextmanager
from functools import partial
from types import SimpleNamespace

import duckdb
import pytest
from typer.testing import CliRunner

import analysis
import cli
import db
import dbt_build
from simulator.sink import DuckDBSink
from stats_engine.metrics import CATALOG


def test_run_experiment_prints_every_metric_and_the_verdict(warehouse):
    result = CliRunner().invoke(cli.app, ["run-experiment"], env={"COLUMNS": "200"})
    assert result.exit_code == 0, result.output
    for metric in CATALOG.values():
        assert metric.label in result.output
    decision = analysis.analyze_experiment().decision
    assert decision.verdict.replace("_", " ").upper() in result.output
    for check in decision.checks:
        assert check.label in result.output


def test_the_readout_fits_into_a_narrow_terminal(warehouse):
    result = CliRunner().invoke(cli.app, ["run-experiment"], env={"COLUMNS": "80"})
    lines = result.output.splitlines()
    assert "…" not in result.output and max(map(len, lines)) <= 80          # nothing is cut off
    guardrail = next(m for m in analysis.analyze_experiment().metrics if m.role == "guardrail")
    row = next(i for i, line in enumerate(lines) if line.startswith("Click-through"))
    assert guardrail.metric.label == "Click-through rate"
    assert f"{guardrail.adjusted_p_value:.2g}" in lines[row]
    assert f"{guardrail.test.ci_lower:.4f} to {guardrail.test.ci_upper:.4f}" in lines[row + 1]
    assert f"raw {guardrail.test.p_value:.2g}" in lines[row + 1]


@pytest.mark.parametrize("command", ["run-experiment", "causal-demo", "sql-benchmark"])
def test_without_a_warehouse_it_says_how_to_make_one(command, tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DUCKDB_PATH", tmp_path / "none.duckdb")
    result = CliRunner().invoke(cli.app, [command])
    assert result.exit_code == 1 and "make demo" in result.output


def test_a_new_demo_asks_before_it_deletes_other_experiments(warehouse_copy, monkeypatch):
    monkeypatch.setattr(cli, "DuckDBSink", partial(DuckDBSink, warehouse_copy))

    def seed(*args, answer=None):
        result = CliRunner().invoke(
            cli.app, ["seed", "--n-users", "1000", "--n-days", "7", *args], input=answer)
        with duckdb.connect(str(warehouse_copy), read_only=True) as con:
            left = con.execute("select experiment_id from raw.experiments order by 1").fetchall()
        return result.exit_code, "mine, mine too and" in result.output, [name for (name,) in left]

    def add_mine():
        with db.write_conn() as con:
            con.execute("insert into raw.experiments (experiment_id) values ('mine too'), ('mine')")

    assert seed() == (0, False, ["exp_001"])                # only the demo, so there's nothing to ask
    add_mine()
    assert seed(answer="n\n") == (1, True, ["exp_001", "mine", "mine too"])
    assert seed() == (1, True, ["exp_001", "mine", "mine too"])         # nobody is there to answer
    assert seed(answer="y\n") == (0, True, ["exp_001"])
    add_mine()
    assert seed("--yes") == (0, False, ["exp_001"])
    warehouse_copy.unlink()
    assert seed() == (0, False, ["exp_001"])
    duckdb.connect(str(warehouse_copy)).execute("drop schema raw cascade").close()
    assert seed() == (0, False, ["exp_001"])


def test_a_new_demo_deletes_nothing_that_it_cannot_look_into(warehouse_copy, monkeypatch):
    @contextmanager
    def busy():
        raise db.WarehouseUnavailable("Another program is using the warehouse.")
        yield

    monkeypatch.setattr(cli, "DuckDBSink", partial(DuckDBSink, warehouse_copy))
    monkeypatch.setattr(cli, "read_conn", busy)
    before = warehouse_copy.stat()
    result = CliRunner().invoke(cli.app, ["seed", "--n-users", "1000", "--n-days", "7"])
    assert result.exit_code == 1 and "Another program is using" in result.output
    assert warehouse_copy.stat() == before


def test_dbt_gets_the_command_and_its_failure_is_passed_on(monkeypatch):
    """`make demo` has to stop here if a model or a data test fails."""
    commands = []

    def run_dbt(command, start_over):
        commands.append((command, start_over))
        return SimpleNamespace(returncode=1)

    monkeypatch.setattr(dbt_build, "run_dbt", run_dbt)
    for args in ([], ["test"], ["run", "--full-refresh"]):
        assert CliRunner().invoke(cli.app, ["dbt", *args]).exit_code == 1
    assert commands == [("build", False), ("test", False), ("run", True)]


def test_an_unexpected_error_keeps_its_traceback(monkeypatch):
    def broken(_):
        raise ValueError("a bug")

    monkeypatch.setattr(analysis, "analyze_experiment", broken)
    result = CliRunner().invoke(cli.app, ["run-experiment"])
    assert isinstance(result.exception, ValueError) and "a bug" not in result.output
