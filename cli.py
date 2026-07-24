"""ExperimentIQ command-line interface.

    python cli.py seed            # simulate events -> DuckDB raw layer
    python cli.py run-experiment  # full statistical readout for the demo experiment
    python cli.py sql-benchmark   # naive vs. mart query timing
    python cli.py causal-demo     # DiD + PSM on the warehouse
    python cli.py power           # sample-size calculator
"""
from __future__ import annotations

import time

import duckdb
import numpy as np
import pandas as pd
import typer
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from config import DEMO_EXPERIMENT_ID, DUCKDB_PATH
import analysis
from simulator.ecommerce_simulator import (
    SimConfig,
    build_assignments,
    build_experiment_row,
    generate_events,
)
from simulator.sink import DuckDBSink, KafkaSink
from simulator.user_profiles import generate_covariates, generate_users
from stats_engine import power as power_mod
from stats_engine.causal import did, psm

app = typer.Typer(add_completion=False, help="ExperimentIQ CLI")
console = Console()


@app.command()
def seed(
    n_users: int = 20_000,
    n_days: int = 21,
    seed: int = 123,
):
    """Simulate an e-commerce experiment and load it into the DuckDB raw layer."""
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


def _sig(p: float, alpha: float = 0.05) -> str:
    return "[green]significant[/]" if p < alpha else "[yellow]not significant[/]"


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
    table.add_column("Estimate (Δ)", justify="right")
    table.add_column("95% CI", justify="right")
    table.add_column("p-value", justify="right")
    table.add_column("Result")

    w = res.revenue_welch
    table.add_row(
        "revenue (Welch)",
        f"{w.estimate:+.3f}",
        f"[{w.ci_lower:.3f}, {w.ci_upper:.3f}]",
        f"{w.p_value:.4g}",
        _sig(w.p_value),
    )
    wc = res.revenue_welch_cuped
    table.add_row(
        f"revenue (CUPED −{res.revenue_cuped.variance_reduction_pct:.0f}% var)",
        f"{wc.estimate:+.3f}",
        f"[{wc.ci_lower:.3f}, {wc.ci_upper:.3f}]",
        f"{wc.p_value:.4g}",
        _sig(wc.p_value),
    )
    pr = res.purchase_rate_delta
    table.add_row(
        "purchase_rate (delta)",
        f"{pr.estimate:+.4f}",
        f"[{pr.ci_lower:.4f}, {pr.ci_upper:.4f}]",
        f"{pr.p_value:.4g}",
        _sig(pr.p_value),
    )
    ct = res.ctr_delta
    table.add_row(
        "ctr (delta)",
        f"{ct.estimate:+.4f}",
        f"[{ct.ci_lower:.4f}, {ct.ci_upper:.4f}]",
        f"{ct.p_value:.4g}",
        _sig(ct.p_value),
    )
    console.print(table)

    # --- CUPED note ----------------------------------------------------------
    raw_w = res.revenue_welch.ci_upper - res.revenue_welch.ci_lower
    cuped_w = wc.ci_upper - wc.ci_lower
    console.print(
        f"\n[bold]CUPED[/]: covariate corr={res.revenue_cuped.correlation:.3f}, "
        f"variance reduced [bold]{res.revenue_cuped.variance_reduction_pct:.1f}%[/], "
        f"CI width {raw_w:.3f} → {cuped_w:.3f}."
    )

    # --- Sequential ----------------------------------------------------------
    console.print(
        f"[bold]Sequential[/]: always-valid p (mSPRT) = {res.always_valid_p:.4g}; "
        f"O'Brien-Fleming 5-look nominal boundaries = "
        f"{[round(p, 4) for p in res.obf_boundary.nominal_p_boundaries]}"
    )

    # --- Novelty -------------------------------------------------------------
    if res.novelty:
        n = res.novelty
        flag = "[red]present[/]" if n.is_novelty_present else "[green]none[/]"
        console.print(
            f"[bold]Novelty[/]: {flag} — early effect {n.early_effect:+.4f} vs "
            f"stabilised {n.stabilised_effect:+.4f} (ratio {n.decay_ratio:.2f}); "
            f"recommend ≥{n.recommended_min_duration_days} days."
        )

    # --- Multiple testing ----------------------------------------------------
    corrected = ", ".join(
        f"{name}: {'reject' if v['reject'] else 'keep'}"
        for name, v in res.corrected.items()
    )
    console.print(f"[bold]Multiple testing[/] (Benjamini-Hochberg): {corrected}")

    # --- Ship recommendation -------------------------------------------------
    safe = (
        not res.srm.is_srm
        and wc.significant
        and not (res.novelty and res.novelty.is_novelty_present)
    )
    verdict = "[green]SAFE TO SHIP[/]" if safe else "[yellow]NOT YET — see flags above[/]"
    console.print(Panel(verdict, title="Decision", border_style="green" if safe else "yellow"))


@app.command()
def results(experiment_id: str = DEMO_EXPERIMENT_ID):
    """Alias for run-experiment."""
    run_experiment(experiment_id)


@app.command("sql-benchmark")
def sql_benchmark(experiment_id: str = DEMO_EXPERIMENT_ID, runs: int = 5):
    """Compare a naive raw-table query against the pre-aggregated mart."""
    con = duckdb.connect(str(DUCKDB_PATH), read_only=True)

    naive = f"""
        select a.variant, avg(e.revenue) as mean_rev, count(*) as n
        from raw.events e
        join raw.assignments a on e.user_id = a.user_id
        where a.experiment_id = '{experiment_id}' and e.event_type = 'purchase'
        group by a.variant
    """
    optimized = f"""
        select variant, avg(revenue) as mean_rev, count(*) as n
        from experiment_metrics
        where experiment_id = '{experiment_id}'
        group by variant
    """

    def bench(sql: str) -> float:
        best = float("inf")
        for _ in range(runs):
            t0 = time.perf_counter()
            con.execute(sql).fetchall()
            best = min(best, time.perf_counter() - t0)
        return best

    naive_s = bench(naive)
    opt_s = bench(optimized)
    con.close()

    table = Table(title="SQL optimization: naive raw join vs. dbt mart")
    table.add_column("Query")
    table.add_column("Best of N (ms)", justify="right")
    table.add_row("naive (raw events ⨝ assignments)", f"{naive_s * 1000:.2f}")
    table.add_row("optimized (experiment_metrics mart)", f"{opt_s * 1000:.2f}")
    table.add_row("[bold]speedup[/]", f"[bold]{naive_s / opt_s:.1f}×[/]")
    console.print(table)
    console.print(
        "[dim]The mart pre-computes the per-user join+aggregate once (via dbt), so "
        "every downstream read is a scan of a small table. The speedup grows with "
        "raw event volume.[/]"
    )


@app.command("causal-demo")
def causal_demo(experiment_id: str = DEMO_EXPERIMENT_ID):
    """Difference-in-Differences and Propensity Score Matching on the warehouse."""
    con = duckdb.connect(str(DUCKDB_PATH), read_only=True)
    m = con.execute(
        "select * from experiment_metrics where experiment_id = ?", [experiment_id]
    ).df()
    con.close()

    # --- DiD: pre-period = pre_exp_revenue, post-period = experiment revenue -
    # Assignment is random, so the control arm's pre->post change captures the
    # time/window trend; the DiD interaction isolates the treatment effect.
    long = pd.concat(
        [
            pd.DataFrame({
                "y": m.pre_exp_revenue, "treated": (m.variant == "treatment").astype(int),
                "post": 0,
            }),
            pd.DataFrame({
                "y": m.revenue, "treated": (m.variant == "treatment").astype(int),
                "post": 1,
            }),
        ],
        ignore_index=True,
    )
    did_res = did.difference_in_differences(long, outcome="y")
    console.print(
        Panel(
            f"ATT = [bold]{did_res.att:+.3f}[/] "
            f"(95% CI [{did_res.ci_lower:.3f}, {did_res.ci_upper:.3f}], "
            f"p={did_res.p_value:.4g})\n"
            "[dim]pre=pre-experiment revenue, post=in-experiment revenue; "
            "treated=treatment arm.[/]",
            title="Difference-in-Differences",
            border_style="cyan",
        )
    )

    # --- PSM: synthetic observational scenario with a KNOWN effect. ----------
    # PSM is pointless on a clean RCT (nothing to correct), and this simulator's
    # treatment effect is heterogeneous, so the RCT arms don't yield a clean ATT
    # ground truth. Instead we demonstrate PSM on a labelled synthetic
    # observational scenario: two pre-treatment covariates drive BOTH self-
    # selection into the feature and the outcome (confounding), and the feature
    # adds a KNOWN constant +8. The naive comparison is biased; PSM matches on the
    # covariates and recovers the true effect while improving covariate balance.
    rng = np.random.default_rng(0)
    n = 5000
    x1, x2 = rng.normal(0, 1, n), rng.normal(0, 1, n)
    treated = (rng.random(n) < 1 / (1 + np.exp(-(0.8 * x1 + 0.5 * x2)))).astype(int)
    true_effect = 8.0
    y = 2.0 * x1 + 1.0 * x2 + true_effect * treated + rng.normal(0, 3, n)
    obs = pd.DataFrame({"treated": treated, "x1": x1, "x2": x2, "y": y})

    naive = y[treated == 1].mean() - y[treated == 0].mean()
    psm_res = psm.propensity_score_matching(obs, "treated", ["x1", "x2"], "y")
    balance = ", ".join(
        f"{k}: {psm_res.smd_before[k]:.2f}→{psm_res.smd_after[k]:.2f}"
        for k in psm_res.smd_before
    )
    console.print(
        Panel(
            f"True effect (injected) = [bold]+{true_effect:.1f}[/]\n"
            f"Naive (confounded) estimate = [bold]{naive:+.2f}[/]  ← biased upward\n"
            f"PSM ATT = [bold]{psm_res.att:+.2f}[/] (SE {psm_res.att_std_err:.2f}), "
            f"matched on {psm_res.n_treated:,} treated units\n"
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
    sink.write("user_covariates", generate_covariates(users))
    sink.write("assignments", assignments)
    sink.close()
    return users, assignments


def _consume_into_duckdb(idle_timeout: float, expected: int | None) -> int:
    """Drain the events topic into raw.events. Returns rows loaded."""
    from simulator import kafka_io

    batch: list[dict] = []
    for rec in kafka_io.consume_events(idle_timeout=idle_timeout, max_records=expected):
        batch.append(rec)
    if not batch:
        return 0
    df = pd.DataFrame(batch)
    df["ts"] = pd.to_datetime(df["ts"])
    df["received_at"] = pd.to_datetime(df["received_at"])
    df["revenue"] = pd.to_numeric(df["revenue"], errors="coerce")
    df["is_bot"] = df["is_bot"].astype(bool)
    sink = DuckDBSink(reset=False)  # append; keep dimension tables
    n = sink.write("events", df)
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
    console.print(f"Consuming back from Kafka → DuckDB…")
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
