"""The CLI readout runs end to end and shows what the analysis decided."""
from typer.testing import CliRunner

import analysis
import cli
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
