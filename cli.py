"""ExperimentIQ command-line interface.

    python cli.py seed              # simulate events -> DuckDB raw layer
    python cli.py dbt build         # raw layer -> models, with data tests
    python cli.py run-experiment    # full statistical readout for the demo experiment
    python cli.py generate-data     # simulated data for an experiment you created
    python cli.py import-data       # real events from a CSV, Parquet or JSON file
    python cli.py sql-benchmark     # naive vs. mart query timing
    python cli.py sync-assignments  # Postgres assignment log -> warehouse
    python cli.py kafka-produce     # simulated data for an experiment, as a stream
    python cli.py kafka-consume     # Kafka -> warehouse; --follow: results that stay up to date
    python cli.py causal-demo       # DiD + PSM on the warehouse
    python cli.py power             # sample-size calculator
"""
from __future__ import annotations

import time
from contextlib import contextmanager
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Annotated, get_args

import duckdb
import typer
from pydantic import ValidationError
from rich import box
from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.progress import track
from rich.table import Table
from typer.core import TyperGroup

from config import DEMO_EXPERIMENT_ID, DUCKDB_PATH
import analysis
import benchmark
import db
import dbt_build
import event_import
import experiment_data
import kafka_io
import kafka_load
import tracking
from assignment_service.models import EventType
from db import WarehouseUnavailable, read_conn
from simulator.ecommerce_simulator import (
    SimConfig,
    build_assignments,
    build_experiment_row,
    build_experiment_version_row,
    generate_events,
)
from simulator.scenarios import SCENARIOS
from simulator.sink import DuckDBSink
from simulator.user_profiles import generate_covariates, generate_users
from stats_engine import power as power_mod

console = Console()


class _Commands(TyperGroup):
    """Some errors only mean that a step is missing. Those print what to do, not a
    traceback."""

    def invoke(self, ctx):
        try:
            return super().invoke(ctx)
        except (analysis.NotAnalysable, WarehouseUnavailable, kafka_io.KafkaUnavailable) as e:
            console.print(f"[red]{e}[/]")
            raise typer.Exit(1)
        except dbt_build.DbtBuildError as e:
            console.print(f"[red]The dbt build failed:[/] {escape(str(e))}", soft_wrap=True)
            raise typer.Exit(1)


app = typer.Typer(cls=_Commands, add_completion=False, help="ExperimentIQ CLI")


@app.command()
def seed(
    n_users: int = 20_000,
    n_days: int = 21,
    seed: int = 123,
    yes: Annotated[bool, typer.Option("--yes", help="Don't ask before deleting experiments.")] = False,
):
    """Simulate the demo experiment into a NEW warehouse, replacing the current one."""
    if not yes and (others := _other_experiments()):
        typer.confirm(
            f"This deletes the warehouse, with {', '.join(others)} and their data. Go on?", abort=True)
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


def _other_experiments() -> list[str]:
    """Those in the warehouse that are not the demo."""
    if not db.DUCKDB_PATH.exists():
        return []
    with read_conn() as con:
        try:
            return [name for (name,) in con.execute(
                "select experiment_id from raw.experiments where experiment_id <> ? order by 1",
                [DEMO_EXPERIMENT_ID]).fetchall()]
        except duckdb.CatalogException:         # it has no tables yet
            return []


DbtCommand = StrEnum("DbtCommand", ["build", "run", "test"])


@app.command()
def dbt(
    command: DbtCommand = typer.Argument(
        "build", help="run: the models. test: the data tests. build: both."
    ),
    full_refresh: bool = typer.Option(
        False, "--full-refresh", help="From scratch, for example after editing raw events by hand."),
):
    """Build the models from the raw layer and check the data.

    Adds what is new since the last build. If more than that has changed, it notices and
    starts from scratch by itself.
    """
    raise typer.Exit(dbt_build.run_dbt(command, start_over=full_refresh).returncode)


_VERDICTS = {
    "ship": ("SHIP", "green"),
    "keep_running": ("KEEP RUNNING", "yellow"),
    "do_not_ship": ("DO NOT SHIP", "red"),
    "invalid": ("INVALID", "red"),
}


_CHANGES = {
    "better": "[green]better[/]",
    "worse": "[red]worse[/]",
    "none": "[dim]no clear change[/]",
}

_ROLES = {"primary": "Primary metric", "guardrail": "Guardrails", "secondary": "Other metrics"}


def _metrics_table(experiment_id: str, res: analysis.AnalysisResult) -> Table:
    """Every metric, laid out as in the dashboard. It fits into a terminal of 80 columns."""
    table = Table(
        title=f"Experiment {experiment_id} — N={res.n_control:,} / {res.n_treatment:,}",
        box=box.SIMPLE_HEAD, show_edge=False, pad_edge=False, padding=(0, 1, 0, 0),
    )
    table.add_column("Metric")
    table.add_column("Control", justify="right")
    table.add_column("Difference\n95% CI", justify="right", no_wrap=True)
    table.add_column("Change", justify="right")
    table.add_column("p-value", justify="right", no_wrap=True)
    table.add_column("Result")
    role = None
    for m in res.metrics:
        if m.role != role:
            role = m.role
            table.add_section()
            table.add_row(f"[bold]{_ROLES[role]}[/]")
        t, show = m.test, m.metric.show
        table.add_row(
            m.metric.label,
            show(m.baseline),
            f"{show(t.estimate, '+')}\n[dim]{show(t.ci_lower)} to {show(t.ci_upper)}[/]",
            "" if m.relative_change is None else f"{m.relative_change:+.1%}",
            f"{t.p_value:.2g}" if role == "primary"
            else f"{m.adjusted_p_value:.2g}\n[dim]raw {t.p_value:.2g}[/]",
            _CHANGES[m.change],
        )
    return table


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

    console.print(_metrics_table(experiment_id, res))
    console.print(
        "\n[dim]P-values are corrected for testing several metrics: Bonferroni for the guardrails, "
        "Benjamini-Hochberg for the others. The primary metric is a single planned test.[/]"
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
            f"stabilized {show(n.stabilized_effect, '+')} ({ratio}{p})."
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


Scenario = Annotated[
    StrEnum("Scenario", list(SCENARIOS)), typer.Option(help="What the change does to users.")]
Users = Annotated[int, typer.Option(min=1_000, max=100_000)]
Days = Annotated[int, typer.Option(min=7, max=28)]
Replace = Annotated[bool, typer.Option(help="Delete the experiment's current data first.")]


@contextmanager
def _data_problems_explained():
    try:
        yield
    except experiment_data.DataExistsError as e:
        console.print(f"[red]{e}.[/] Add --replace to start over.")
        raise typer.Exit(1)
    except ValueError as e:
        console.print(f"[red]{e}[/]")
        raise typer.Exit(1)


@app.command("generate-data")
def generate_data(
    experiment_id: str,
    scenario: Scenario = "winner",
    users: Users = experiment_data.DEFAULT_USERS,
    days: Days = experiment_data.DEFAULT_DAYS,
    replace: Replace = False,
):
    """Simulate users and events for an experiment you created, and build its marts."""
    console.print(f"Simulating [bold]{users:,}[/] users over [bold]{days}[/] days, then dbt…")
    with _data_problems_explained():
        loaded = experiment_data.generate(
            experiment_id, scenario, n_users=users, n_days=days, replace=replace
        )
    title, color = _VERDICTS[loaded.scenario.expected_verdict]
    console.print(
        f"[green]Loaded[/] {loaded.n_events:,} events, {loaded.start_date:%Y-%m-%d} to "
        f"{loaded.end_date:%Y-%m-%d}. Given enough users, the right verdict is "
        f"[bold {color}]{title}[/].\n"
        f"Next: [bold].venv/bin/python cli.py run-experiment --experiment-id {experiment_id}[/]"
    )
    _record(experiment_id, f"generated data: {loaded.scenario.name}")


@app.command("import-data")
def import_data(
    experiment_id: str,
    events: Path = typer.Argument(..., exists=True, dir_okay=False, help="CSV, Parquet or JSON."),
    assignments: Path = typer.Option(
        None, exists=True, dir_okay=False,
        help="A second file with every user's group, if the events don't say it."),
    column: list[str] = typer.Option(
        [], metavar="THEIRS=OURS", help="What a column is, such as visitor=user_id. =event_id: "
        f"there is no such column. Ours are {', '.join(event_import.EVENT_COLUMNS)}."),
    assignment_column: list[str] = typer.Option(
        [], metavar="THEIRS=OURS", help="The same for the second file. Ours are "
        f"{', '.join(event_import.ASSIGNMENT_COLUMNS)}."),
    event: list[str] = typer.Option(
        [], metavar="THEIRS=OURS", help="What an event is, such as order_done=purchase. scroll=: "
        f"leave it out. Ours are {', '.join(get_args(EventType))}."),
    group: list[str] = typer.Option(
        [], metavar="THEIRS=OURS", help="Which group is which, such as blue=control. red=: leave "
        "it out."),
    first_day: datetime = typer.Option(
        None, formats=["%Y-%m-%d"], help="Of the experiment. What came before is history."),
    last_day: datetime = typer.Option(None, formats=["%Y-%m-%d"]),
    day_first: bool = typer.Option(
        None, "--day-first/--month-first", help="What a date such as 6/1/2026 starts with."),
    skip_bad_rows: bool = typer.Option(False, help="Leave out the rows that have a problem."),
    add: bool = typer.Option(
        None, "--add/--replace", help="If the experiment has data already."),
    dry_run: bool = typer.Option(False, help="Only check the files."),
):
    """Import real events for an experiment you created, and build its marts.

    The files are checked first. If something has to be settled, nothing is written.
    """
    try:
        options = event_import.ImportOptions(
            columns={ours: theirs for theirs, ours in _pairs(column)},
            assignment_columns={ours: theirs for theirs, ours in _pairs(assignment_column)},
            events=dict(_pairs(event)), groups=dict(_pairs(group)),
            first_day=first_day and first_day.date(), last_day=last_day and last_day.date(),
            date_order=None if day_first is None else "day_first" if day_first else "month_first",
            existing=None if add is None else "add" if add else "replace",
            skip_bad_rows=skip_bad_rows,
        )
    except ValidationError as e:
        raise typer.BadParameter("; ".join(f"{p['loc'][1]}: {p['msg']}" for p in e.errors()))
    run = event_import.check if dry_run else event_import.import_data
    try:
        report = run(experiment_id, events, assignments, options)
    except event_import.NotReady as e:
        report = e.report
    except (ValueError, experiment_data.DataExistsError) as e:
        console.print(f"[red]{escape(str(e))}[/]")
        raise typer.Exit(1)

    _show_import(report)
    if not report.ready:
        console.print("[red]Nothing was imported.[/] `.venv/bin/python cli.py import-data --help` "
                      "lists the options that settle this.")
        raise typer.Exit(1)
    if not report.saved:
        console.print("[green]Ready.[/] Without --dry-run, this would be imported.")
        return
    known = report.saved.n_known_events
    console.print(
        f"[green]Imported[/] {report.saved.n_events:,} events and {report.saved.n_users:,} users"
        + (f". {known:,} events were there already" if known else "") + ".\n"
        f"Next: [bold].venv/bin/python cli.py run-experiment --experiment-id {experiment_id}[/]"
    )
    _record(experiment_id, f"imported {events.name}")


def _pairs(texts: list[str]) -> list[tuple[str, str]]:
    """``["blue=control"]`` -> ``[("blue", "control")]``"""
    if wrong := [text for text in texts if "=" not in text]:
        raise typer.BadParameter(f"there is no = in '{wrong[0]}'")
    return [(theirs, ours) for theirs, _, ours in (text.rpartition("=") for text in texts)]


def _show_import(report: event_import.ImportReport) -> None:
    for columns, found, title in (
        (report.all_columns, report.columns, "Events"),
        (report.all_assignment_columns, report.assignment_columns, "Groups"),
    ):
        if not columns:
            continue
        table = Table(title=f"{title}: columns", title_justify="left")
        table.add_column("Here")
        table.add_column("In the file")
        for ours, theirs in found.items():
            table.add_row(ours, escape(theirs))
        console.print(table)
        if unused := [c for c in columns if c not in found.values()]:
            console.print(f"[dim]Not used: {escape(', '.join(unused))}[/]")

    for found, title, unit in (
        (report.events, "Event", "Rows"), (report.groups, "Group", "Users"),
    ):
        if not found:
            continue
        table = Table()
        table.add_column(f"{title} in the file")
        table.add_column(unit, justify="right")
        table.add_column("Here")
        for f in found:
            table.add_row(escape(f.name), f"{f.count:,}",
                          f.means or ("[yellow]not known[/]" if f.means is None else "left out"))
        console.print(table)

    if report.n_events:
        console.print(
            f"{report.n_events:,} events of {report.n_control:,} users in control and "
            f"{report.n_treatment:,} in treatment, {report.first_event:%Y-%m-%d} to "
            f"{report.last_event:%Y-%m-%d}."
            + (f" {report.n_earlier_events:,} more are from before they took part."
               if report.n_earlier_events else ""))
    for texts, mark in (
        (report.notes, "[dim]·[/]"), (report.bad_rows, "[yellow]![/]"), (report.problems, "[red]✗[/]"),
    ):
        for text in texts:
            console.print(f"{mark} {escape(text)}", soft_wrap=True)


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
            f"[dim]Simulated: a change launched in one of two regions in week "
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
            f"Users vs. others = [bold]{p['naive_estimate']:+.2f}[/]  ← includes that they spend more anyway\n"
            f"PSM = [bold]{p['att']:+.2f}[/] (95% CI [{p['ci_lower']:.2f}, {p['ci_upper']:.2f}]), "
            f"from {p['n_treated']:,} matched users\n"
            f"How far apart the groups are (standardized mean difference): {balance}\n"
            "[dim]Simulated: people who order and visit more also choose the feature more often. "
            "Matching compares each of them with somebody who was just as likely to.[/]",
            title="Propensity Score Matching: a feature that people choose to use",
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


@app.command("kafka-produce")
def kafka_produce(
    experiment_id: str,
    scenario: Scenario = "winner",
    users: Users = experiment_data.DEFAULT_USERS,
    days: Days = experiment_data.DEFAULT_DAYS,
    replace: Replace = False,
    rate: int = typer.Option(
        None, min=1, help="Messages per second. Without it, as many as possible."),
):
    """Simulate an experiment like generate-data does, and send it through Kafka.

    Users and events come in the order in which they happened. Load them with kafka-consume.
    """
    if not kafka_io.is_up():
        raise kafka_io.KafkaUnavailable
    console.print(f"Simulating [bold]{users:,}[/] users over [bold]{days}[/] days…")
    seconds = 0.0

    def send(assignments, events):
        nonlocal seconds
        start = time.monotonic()
        messages = kafka_io.in_order(assignments, events)
        total = len(assignments) + len(events)
        kafka_io.publish(track(messages, "Sending to Kafka…", total, console=console), rate)
        seconds = time.monotonic() - start

    with _data_problems_explained():
        sent = experiment_data.load(
            experiment_id, scenario, n_users=users, n_days=days, replace=replace, send=send)
    console.print(
        f"[green]Sent[/] {sent.n_events:,} events and {sent.n_users:,} assignments in "
        f"{seconds:.1f} s, {(sent.n_events + sent.n_users) / seconds:,.0f} per second.\n"
        "Next, unless it is running already: [bold]make kafka-consume[/]"
    )


@app.command("kafka-consume")
def kafka_consume(
    follow: bool = typer.Option(
        False, "--follow", help="Don't stop, and rebuild the models whenever something is new."),
    every: float = typer.Option(10, min=1, help="With --follow: seconds between two looks."),
):
    """Load the events and assignments that are waiting in Kafka into the warehouse."""
    def tell(text: str) -> None:
        console.print(f"[dim]{datetime.now():%H:%M:%S}[/] {escape(text)}", soft_wrap=True)

    if follow:
        tell(f"Loading what arrives in Kafka, every {every:g} seconds. Ctrl-C ends it.")
        try:
            kafka_load.follow(every, tell)
        except KeyboardInterrupt:
            tell("Stopped. The next time it goes on from here.")
            return
    with kafka_load.Loader() as loader:
        loaded = loader.load()
    console.print(f"[green]Loaded[/] {escape(str(loaded))}", soft_wrap=True)
    if loaded.n_stored:
        console.print("Next: [bold]make dbt-build[/]")


if __name__ == "__main__":
    app()
