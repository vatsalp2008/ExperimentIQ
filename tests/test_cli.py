"""The CLI readout runs end to end and shows what the analysis decided. If a step is
missing, it says which one."""
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

import analysis
import cli
import db
import dbt_build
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


@pytest.mark.parametrize("command", ["run-experiment", "causal-demo", "sql-benchmark"])
def test_without_a_warehouse_it_says_how_to_make_one(command, tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DUCKDB_PATH", tmp_path / "none.duckdb")
    result = CliRunner().invoke(cli.app, [command])
    assert result.exit_code == 1 and "make demo" in result.output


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
