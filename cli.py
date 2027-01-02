"""ExperimentIQ command-line interface.

    python cli.py seed              # simulate events -> DuckDB raw layer
    python cli.py dbt build         # raw layer -> models, with data tests
    python cli.py run-experiment    # full statistical readout for the demo experiment
    python cli.py generate-data     # simulated data for an experiment you created
    python cli.py sql-benchmark     # naive vs. mart query timing
    python cli.py sync-assignments  # Postgres assignment log -> warehouse
    python cli.py causal-demo       # DiD + PSM on the warehouse
    python cli.py power             # sample-size calculator
"""
from __future__ import annotations

import time
from enum import StrEnum

import typer
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from typer.core import TyperGroup

from config import DEMO_EXPERIMENT_ID, DUCKDB_PATH
import analysis
import benchmark
import dbt_build
import experiment_data
import tracking
from db import WarehouseUnavailable, read_conn
from simulator.ecommerce_simulator import (
    SimConfig,
    build_assignments,
    build_experiment_row,
    build_experiment_version_row,
    generate_events,
)
from simulator.scenarios import SCENARIOS
from simulator.sink import DuckDBSink, KafkaSink
from simulator.user_profiles import generate_covariates, generate_users
from stats_engine import power as power_mod

console = Console()


class _Commands(TyperGroup):
    """Some errors only mean that a step is missing. Those print what to do, not a
    traceback."""

    def invoke(self, ctx):
        try:
            return super().invoke(ctx)
        except (analysis.NotAnalysable, WarehouseUnavailable) as e:
            console.print(f"[red]{e}[/]")
            raise typer.Exit(1)


app = typer.Typer(cls=_Commands, add_completion=False, help="ExperimentIQ CLI")


@app.command()
def seed(
    n_users: int = 20_000,
    n_days: int = 21,
    seed: int = 123,
):
    """Simulate the demo experiment into a NEW warehouse, replacing the current one."""
    cfg = SimConfig(n_users=n_users, n_days=n_days, seed=seed)
    console.print(f"Simulating [bold]{n_users:,}[/] users over [bold]{n_days}[/] days…")

    t0 = time.time()
    users = generate_users(cfg.n_users)
    covariates = generate_covariates(users)
    assignments = build_assignments(users, cfg)
    experiment = build_experiment_row(cfg)
    events = generate_events(users, assignments, cfg)
    gen_s = time.time() - t0

    sink = DuckDBSink(reset=True)
    for table, df in [
        ("experiments", experiment),
        ("experiment_versions", build_experiment_version_row(cfg)),
        ("user_covariates", covariates),
        ("assignments", assignments),
        ("events", events),
    ]:
        sink.write(table, df)
    sink.close()

    console.print(
        f"[green]Seeded[/] {len(events):,} events, {len(assignments):,} assignments "
        f"in {gen_s:.1f}s → {DUCKDB_PATH.name}"
    )
    console.print("Next: [bold]make dbt-build[/] then [bold]make run-experiment[/]")


DbtCommand = StrEnum("DbtCommand", ["build", "run", "test"])


@app.command()
def dbt(
    command: DbtCommand = typer.Argument(
        "build", help="run: the models. test: the data tests. build: both."
    ),
):
    """Build the models from the raw layer and check the data."""
    raise typer.Exit(dbt_build.run_dbt(command).returncode)


_VERDICTS = {
    "ship": ("SHIP", "green"),
    "keep_running": ("KEEP RUNNING", "yellow"),
    "do_not_ship": ("DO NOT SHIP", "red"),
    "invalid": ("INVALID", "red"),
}


_CHANGES = {
    "better": "[green]better[/]",
    "worse": "[red]worse[/]",
    "none": "[dim]no significant change[/]",
}


@app.command("run-experiment")
def run_experiment(experiment_id: str = DEMO_EXPERIMENT_ID):
    """Print the full statistical readout for an experiment."""
    res = analysis.analyze_experiment(experiment_id)

    # --- SRM hard block ------------------------------------------------------
    if res.srm.is_srm:
        console.print(
            Panel(
                f"[bold red]SRM DETECTED[/] — observed treatment split "
                f"{res.srm.observed_split:.4f} vs expected {res.srm.expected_split:.2f} "
                f"(chi2={res.srm.chi2_stat:.1f}, p={res.srm.p_value:.4g}).\n"
                "Results are INVALID until the pipeline bug is fixed.",
                title="Sample Ratio Mismatch",
                border_style="red",
            )
        )
    else:
        console.print(
            f"[green]SRM check passed[/] — split {res.srm.observed_split:.4f} "
            f"(p={res.srm.p_value:.3f}). Arms are comparable.\n"
        )

    table = Table(title=f"Experiment {experiment_id} — N={res.n_control:,} / {res.n_treatment:,}")
    table.add_column("Metric")
    table.add_column("Role")
    table.add_column("Control", justify="right")
    table.add_column("Δ", justify="right")
    table.add_column("95% CI", justify="right")
    table.add_column("p-value", justify="right")
    table.add_column("corrected", justify="right")
    table.add_column("Result")
    for m in res.metrics:
        t, show = m.test, m.metric.show
        change = f" ({m.relative_change:+.1%})" if m.relative_change is not None else ""
        table.add_row(
            m.metric.label,
            m.role,
            show(m.baseline),
            f"{show(t.estimate, '+')}{change}",
            f"{show(t.ci_lower)} to {show(t.ci_upper)}",
            f"{t.p_value:.4g}",
            "" if m.role == "primary" else f"{m.adjusted_p_value:.4g}",
            _CHANGES[m.change],
        )
    console.print(table)
    console.print(
        "[dim]Corrected p-values: Bonferroni across the guardrails, Benjamini-Hochberg "
        "across the secondary metrics. The primary metric is a single planned test.[/]"
    )
    if res.without_data:
        console.print(f"[dim]No data for: {', '.join(m.label for m in res.without_data)}.[/]")
    console.print()

    # --- CUPED note ----------------------------------------------------------
    for m in (m for m in res.metrics if m.cuped):
        raw_w = m.unadjusted.ci_upper - m.unadjusted.ci_lower
        cuped_w = m.test.ci_upper - m.test.ci_lower
        console.print(
            f"[bold]CUPED[/] on {m.metric.label.lower()}: "
            f"covariate corr={m.cuped.correlation:.3f}, "
            f"variance reduced [bold]{m.cuped.variance_reduction_pct:.1f}%[/], "
            f"CI width {raw_w:.4f} → {cuped_w:.4f} "
            f"(without it: Δ {m.unadjusted.estimate:+.4f}, p={m.unadjusted.p_value:.4g})."
        )

    # --- Sequential ----------------------------------------------------------
    seq = analysis.sequential_readout(experiment_id)
    looks = ", ".join(
        f"day {look.day}: {'still to come' if look.p_value is None else f'{look.p_value:.2g}'}"
        f" vs {look.boundary:.2g}{' [green]✓[/]' if look.crossed else ''}"
        for look in seq.looks
    )
    console.print(
        f"[bold]Sequential[/]: always-valid p (mSPRT) = {res.always_valid_p:.4g}. "
        f"O'Brien-Fleming looks, p vs bound — {looks}. "
        + (f"Checking daily for p < {seq.alpha} would have stopped on day "
           f"{seq.peeking_stop}, which is not valid." if seq.peeking_stop else "")
    )

    # --- Novelty -------------------------------------------------------------
    if res.novelty:
        n = res.novelty
        flag = {
            "present": "[red]present[/]",
            "possible": "[yellow]possible[/]",
            "none": "[green]none[/]",
        }[n.status]
        ratio = f"ratio {n.decay_ratio:.2f}" if n.decay_ratio is not None else "effect gone"
        p = f", p={n.p_value:.2f}" if n.p_value is not None else ""
        show = res.primary.metric.show
        console.print(
            f"[bold]Novelty[/]: {flag} — early effect {show(n.early_effect, '+')} vs "
            f"stabilised {show(n.stabilised_effect, '+')} ({ratio}{p})."
        )

    # --- Bayesian ------------------------------------------------------------
    b = res.bayesian
    console.print(
        f"[bold]Bayesian[/] (Beta-Binomial, conversion): "
        f"P(treatment > control) = [bold]{b.prob_treatment_better:.3f}[/]; "
        f"expected lift {b.expected_absolute_lift:+.4f} "
        f"(95% CrI [{b.ci_lower:.4f}, {b.ci_upper:.4f}]); "
        f"expected loss if ship treatment = {b.expected_loss_treatment:.5f}"
    )

    # --- Ship decision -------------------------------------------------------
    d = res.decision
    title, color = _VERDICTS[d.verdict]
    marks = {"pass": "[green]✓[/]", "warn": "[yellow]![/]", "fail": "[red]✗[/]"}
    checks = "\n".join(f"{marks[c.status]} {c.label}: {c.detail}" for c in d.checks)
    console.print(
        Panel(
            f"[bold {color}]{title}[/] — {d.reason}\n\n{checks}",
            title="Decision",
            border_style=color,
        )
    )
    _record(experiment_id, "run-experiment", res)


def _record(experiment_id: str, source: str, result=None):
    """Keep the readout in MLflow, if that is running."""
    if url := tracking.record(experiment_id, source, result):
        console.print(f"[dim]Recorded in MLflow:[/] {url}", soft_wrap=True)


ScenarioName = StrEnum("ScenarioName", list(SCENARIOS))


@app.command("generate-data")
def generate_data(
    experiment_id: str,
    scenario: ScenarioName = typer.Option("winner", help="What the change does to users."),
    users: int = typer.Option(experiment_data.DEFAULT_USERS, min=1_000, max=100_000),
    days: int = typer.Option(experiment_data.DEFAULT_DAYS, min=7, max=28),
    replace: bool = typer.Option(False, help="Delete the experiment's current data first."),
):
    """Simulate users and events for an experiment you created, and build its marts."""
    console.print(f"Simulating [bold]{users:,}[/] users over [bold]{days}[/] days, then dbt…")
    try:
        loaded = experiment_data.generate(
            experiment_id, scenario, n_users=users, n_days=days, replace=replace
        )
    except experiment_data.DataExistsError as e:
        console.print(f"[red]{e}.[/] Add --replace to start over.")
        raise typer.Exit(1)
    except ValueError as e:
        console.print(f"[red]{e}[/]")
        raise typer.Exit(1)
    title, color = _VERDICTS[loaded.scenario.expected_verdict]
    console.print(
        f"[green]Loaded[/] {loaded.n_events:,} events, {loaded.start_date:%Y-%m-%d} to "
        f"{loaded.end_date:%Y-%m-%d}. Given enough users, the right verdict is "
        f"[bold {color}]{title}[/].\n"
        f"Next: [bold]python cli.py run-experiment --experiment-id {experiment_id}[/]"
    )
    _record(experiment_id, f"generated data: {loaded.scenario.name}")


@app.command()
def results(experiment_id: str = DEMO_EXPERIMENT_ID):
    """Alias for run-experiment."""
    run_experiment(experiment_id)


@app.command("sql-benchmark")
def sql_benchmark(experiment_id: str = DEMO_EXPERIMENT_ID, runs: int = 5):
    """Time one question against raw events and against the dbt mart."""
    with read_conn() as con:
        res = benchmark.run(con, experiment_id, runs=runs)

    table = Table(title=f"Revenue per user, per variant — {res.n_events:,} raw events")
    table.add_column("Query")
    table.add_column(f"Best of {runs} (ms)", justify="right")
    table.add_row("from raw events", f"{res.raw_ms:.2f}")
    table.add_row("from the experiment_metrics mart", f"{res.mart_ms:.2f}")
    table.add_row("[bold]speedup[/]", f"[bold]{res.speedup:.0f}×[/]")
    console.print(table)
    if not res.rows_match:
        console.print(
            "[red]The two queries disagree[/], so the timing means nothing. "
            "The marts are probably stale — run [bold]make dbt-build[/]."
        )
        raise typer.Exit(1)
    console.print(
        "[dim]Both queries return the same rows. dbt does the cleaning, joining and "
        "per-user totals once, so every later read only scans a small table.[/]"
    )


@app.command("sync-assignments")
def sync_assignments():
    """Copy the assignment service's log (Postgres) into the warehouse."""
    from assignment_service.log import LogUnavailable
    from assignment_service.sync import copy_to_warehouse

    try:
        n = copy_to_warehouse()
    except LogUnavailable as e:
        console.print(f"[red]{e}[/]")
        raise typer.Exit(1)
    console.print(f"[green]Copied[/] {n:,} new assignments into raw.assignments.")
    if n:
        console.print("Next: [bold]make dbt-build[/]")


@app.command("causal-demo")
def causal_demo(experiment_id: str = DEMO_EXPERIMENT_ID):
    """Difference-in-Differences and Propensity Score Matching on the warehouse."""
    res = analysis.run_causal_demo(experiment_id)
    d = res.did
    console.print(
        Panel(
            f"ATT = [bold]{d['att']:+.3f}[/] "
            f"(95% CI [{d['ci_lower']:.3f}, {d['ci_upper']:.3f}], p={d['p_value']:.4g})\n"
            "[dim]pre=pre-experiment revenue, post=in-experiment revenue; "
            "treated=treatment arm.[/]",
            title="Difference-in-Differences on this experiment",
            border_style="cyan",
        )
    )
    s = res.did_scenario
    console.print(
        Panel(
            f"True effect (injected) = [bold]+{s['true_effect']:.1f}[/]\n"
            f"After vs. before = [bold]{s['after_vs_before']:+.2f}[/]  ← includes the growth both regions had\n"
            f"Region vs. region = [bold]{s['region_vs_region']:+.2f}[/]  ← includes their old difference\n"
            f"DiD = [bold]{s['att']:+.2f}[/] (95% CI [{s['ci_lower']:.2f}, {s['ci_upper']:.2f}]); "
            f"parallel trends before the launch: p={s['parallel_trends_p']:.2f}\n"
            f"[dim]Labelled synthetic scenario: a change launched in one of two regions in week "
            f"{s['launch_week']}, weekly sales of {s['n_stores']} stores in each.[/]",
            title="Difference-in-Differences: a launch in one region",
            border_style="cyan",
        )
    )
    p = res.psm
    balance = ", ".join(
        f"{k}: {p['smd_before'][k]:.2f}→{p['smd_after'][k]:.2f}" for k in p["smd_before"]
    )
    console.print(
        Panel(
            f"True effect (injected) = [bold]+{p['true_effect']:.1f}[/]\n"
            f"Naive (confounded) estimate = [bold]{p['naive_estimate']:+.2f}[/]  ← biased upward\n"
            f"PSM ATT = [bold]{p['att']:+.2f}[/] (SE {p['att_std_err']:.2f}), "
            f"matched on {p['n_treated']:,} treated units\n"
            f"Covariate balance (SMD before→after): {balance}\n"
            "[dim]Labelled synthetic observational scenario: adoption and outcome "
            "share two confounders and the feature adds a fixed +8. The naive "
            "comparison over-states it; PSM matches like-for-like, recovers the true "
            "effect, and shrinks the covariate imbalance.[/]",
            title="Propensity Score Matching (synthetic observational)",
            border_style="cyan",
        )
    )


@app.command()
def power(
    baseline_rate: float = 0.05,
    mde: float = 0.01,
    alpha: float = 0.05,
    target_power: float = 0.80,
    daily_traffic_per_variant: int = 5000,
):
    """Sample-size calculator for a two-proportion experiment."""
    res = power_mod.calculate_sample_size(
        baseline_rate, mde, alpha, target_power,
        daily_traffic_per_variant=daily_traffic_per_variant,
    )
    table = Table(title="Power analysis")
    table.add_column("Parameter")
    table.add_column("Value", justify="right")
    table.add_row("baseline rate", f"{baseline_rate:.3f}")
    table.add_row("minimum detectable effect", f"{mde:.3f}")
    table.add_row("alpha / power", f"{alpha} / {target_power}")
    table.add_row("[bold]n per variant[/]", f"[bold]{res.n_per_variant:,}[/]")
    table.add_row("total n", f"{res.total_n:,}")
    if res.estimated_days_to_significance:
        table.add_row("estimated days", f"{res.estimated_days_to_significance:.1f}")
    console.print(table)


def _seed_dimensions(cfg: SimConfig):
    """Write experiments/assignments/covariates to DuckDB, return (users, assignments)."""
    users = generate_users(cfg.n_users)
    assignments = build_assignments(users, cfg)
    sink = DuckDBSink(reset=True)  # fresh warehouse, empty raw.events
    sink.write("experiments", build_experiment_row(cfg))
    sink.write("experiment_versions", build_experiment_version_row(cfg))
    sink.write("user_covariates", generate_covariates(users))
    sink.write("assignments", assignments)
    sink.close()
    return users, assignments


def _consume_into_duckdb(idle_timeout: float, expected: int | None) -> int:
    """Drain the events topic into raw.events. Returns rows loaded."""
    from simulator import kafka_io

    events = kafka_io.records_to_frame(
        kafka_io.consume_events(idle_timeout=idle_timeout, max_records=expected)
    )
    if events.empty:
        return 0
    sink = DuckDBSink(reset=False)  # append; keep dimension tables
    n = sink.write("events", events)
    sink.close()
    return n


@app.command("kafka-seed")
def kafka_seed(n_users: int = 20_000, n_days: int = 21, seed: int = 123):
    """Seed dimension tables into DuckDB (run before producing/consuming)."""
    cfg = SimConfig(n_users=n_users, n_days=n_days, seed=seed)
    _seed_dimensions(cfg)
    console.print("[green]Seeded[/] experiments/assignments/user_covariates into DuckDB.")


@app.command("kafka-produce")
def kafka_produce(n_users: int = 20_000, n_days: int = 21, seed: int = 123):
    """Generate events and publish them to the Kafka 'raw-events' topic."""
    from simulator import kafka_io

    if not kafka_io.broker_reachable():
        console.print(f"[red]No Kafka broker at {kafka_io.BOOTSTRAP}[/] — run `make up` first.")
        raise typer.Exit(1)
    cfg = SimConfig(n_users=n_users, n_days=n_days, seed=seed)
    users = generate_users(cfg.n_users)
    assignments = build_assignments(users, cfg)
    events = generate_events(users, assignments, cfg)
    console.print(f"Publishing [bold]{len(events):,}[/] events to '{kafka_io.EVENTS_TOPIC}'…")
    n = KafkaSink().write("events", events)
    console.print(f"[green]Published[/] {n:,} events.")


@app.command("kafka-consume")
def kafka_consume(idle_timeout: float = 5.0):
    """Consume events from Kafka and load them into DuckDB raw.events."""
    from simulator import kafka_io

    if not kafka_io.broker_reachable():
        console.print(f"[red]No Kafka broker at {kafka_io.BOOTSTRAP}[/] — run `make up` first.")
        raise typer.Exit(1)
    console.print("Consuming events (until the stream is idle)…")
    n = _consume_into_duckdb(idle_timeout, expected=None)
    console.print(f"[green]Loaded[/] {n:,} events into DuckDB. Next: [bold]make dbt-build[/]")


@app.command("kafka-roundtrip")
def kafka_roundtrip(n_users: int = 20_000, n_days: int = 21, seed: int = 123):
    """Full streaming demo in one process: seed → produce → consume → verify."""
    from simulator import kafka_io

    if not kafka_io.broker_reachable():
        console.print(f"[red]No Kafka broker at {kafka_io.BOOTSTRAP}[/] — run `make up` first.")
        raise typer.Exit(1)

    cfg = SimConfig(n_users=n_users, n_days=n_days, seed=seed)
    users, assignments = _seed_dimensions(cfg)
    events = generate_events(users, assignments, cfg)

    console.print(f"Producing [bold]{len(events):,}[/] events → Kafka…")
    published = KafkaSink().write("events", events)
    console.print("Consuming back from Kafka → DuckDB…")
    loaded = _consume_into_duckdb(idle_timeout=6.0, expected=published)

    ok = loaded == published
    console.print(
        f"[{'green' if ok else 'red'}]{'✓' if ok else '✗'}[/] "
        f"published {published:,} == loaded {loaded:,}: {ok}. "
        "Next: [bold]make dbt-build && make run-experiment[/]"
    )
    if not ok:
        raise typer.Exit(1)


if __name__ == "__main__":
    app()
