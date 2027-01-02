"""How long do builds and queries take with ten million events? `make scale-benchmark`

Simulates ten experiments in a temporary warehouse, apart from the real one, and measures
- building all dbt models from scratch,
- a build after one more day of events, which only adds that day,
- one question, answered from the raw events and from the mart (see benchmark.py).

It takes about two minutes and 2 GB of disk space, which is free again afterwards.
"""
from __future__ import annotations

import argparse
import multiprocessing
import os
import shutil
import statistics
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor
from itertools import cycle, islice
from pathlib import Path

GB_PER_MILLION_EVENTS = 0.2      # raw events and models, with room to build them anew
EVENTS_PER_USER = 11.5           # roughly, over 21 days


def load(experiment_id: str, scenario: str, n_users: int) -> int:
    """Simulate one experiment. Runs in a process of its own."""
    import experiment_data

    return experiment_data.load(experiment_id, scenario, n_users=n_users).n_events


def simulate(experiments: list[str], n_users: int) -> int:
    from db import write_conn
    from simulator.scenarios import SCENARIOS

    with write_conn() as con:
        for experiment_id in experiments:
            con.execute(
                "insert into raw.experiments by name select ? as experiment_id, 'draft' as status, "
                "'revenue' as primary_metric, ['error_rate', 'load_time_p95'] as guardrail_metrics, "
                "0.5 as traffic_split, 0.1 as min_effect", [experiment_id])
    # Four at a time: each needs up to 1 GB of memory. They take turns when writing.
    with ProcessPoolExecutor(4, multiprocessing.get_context("spawn")) as pool:
        n = len(experiments)
        return sum(pool.map(load, experiments, islice(cycle(SCENARIOS), n), [n_users] * n))


def add_a_day() -> int:
    """Every experiment goes on for another day, which looks like its last one."""
    from db import write_conn

    with write_conn() as con:
        n = con.execute(
            "insert into raw.events by name "
            "select * exclude (loaded_at) replace ("
            "  event_id || '+' as event_id, session_id || '+' as session_id,"
            "  ts + interval 1 day as ts, received_at + interval 1 day as received_at) "
            "from raw.events "
            "where ts::date = (select max(end_date)::date - 1 from raw.experiments)"
        ).fetchall()[0][0]
        con.execute("update raw.experiments set end_date = end_date + interval 1 day")
    return n


def build(folder: Path, **options) -> float:
    """Seconds, including the start of dbt and all data tests."""
    import dbt_build
    from config import DUCKDB_PATH

    start = time.perf_counter()
    result = dbt_build.run_dbt("build", DUCKDB_PATH, folder, quiet=True, **options)
    if result.returncode:
        raise SystemExit(result.stdout[-2000:])
    return time.perf_counter() - start


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--experiments", type=int, default=10)
    parser.add_argument("--users", type=int, default=88_000, help="per experiment")
    parser.add_argument("--days", type=int, default=3, help="how many days to add, one build each")
    args = parser.parse_args()

    needed = args.experiments * args.users * EVENTS_PER_USER / 1e6 * GB_PER_MILLION_EVENTS
    with tempfile.TemporaryDirectory(prefix="experimentiq-scale-") as name:
        folder = Path(name)
        free = shutil.disk_usage(folder).free / 1e9
        if free < needed + 5:
            raise SystemExit(f"This needs {needed:.1f} GB of disk space and leaves 5 GB free, "
                             f"but there are only {free:.1f} GB. Try fewer --users.")
        # Before anything of the project is imported, here and in the other processes.
        os.environ["EXPERIMENTIQ_DUCKDB"] = str(folder / "scale.duckdb")
        measure(folder, args.experiments, args.users, args.days)


def measure(folder: Path, n_experiments: int, n_users: int, n_days: int) -> None:
    import benchmark
    from config import DUCKDB_PATH
    from db import read_conn
    from simulator.sink import DuckDBSink

    DuckDBSink().close()                        # an empty warehouse
    experiments = [f"scale_{i:02}" for i in range(1, n_experiments + 1)]
    print(f"Simulating {n_experiments} experiments with {n_users:,} users each…", flush=True)
    n_events = simulate(experiments, n_users)
    print(f"{n_events:,} events\n")

    print(f"Build from scratch           {build(folder):5.1f} s", flush=True)
    print(f"  raw events and models      {DUCKDB_PATH.stat().st_size / 1e6:5.0f} MB")
    sizes, seconds = [], []
    for _ in range(n_days):
        sizes.append(add_a_day())
        seconds.append(build(folder))
    print(f"Build after one more day     {statistics.median(seconds):5.1f} s   "
          f"({statistics.median(sizes):,.0f} new events)", flush=True)
    print(f"  the same from scratch      {build(folder, start_over=True):5.1f} s\n")

    with read_conn() as con:
        result = benchmark.run(con, experiments[0])
    print(f"Revenue per user of one experiment, out of {result.n_events:,} events:\n"
          f"  from the raw events        {result.raw_ms:5.0f} ms\n"
          f"  from the mart              {result.mart_ms:5.1f} ms   {result.speedup:.0f}× faster, "
          f"{'same' if result.rows_match else 'NOT THE SAME'} answer")


if __name__ == "__main__":
    main()
