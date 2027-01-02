"""The benchmark behind the numbers in the README, with a handful of users."""
import os
import subprocess
import sys

from config import ROOT


def test_it_measures_in_a_warehouse_of_its_own_and_cleans_up(tmp_path):
    untouched = tmp_path / "mine.duckdb"
    result = subprocess.run(
        [sys.executable, ROOT / "scale_benchmark.py", "--experiments", "2", "--users", "1000", "--days", "1"],
        env={**os.environ, "TMPDIR": str(tmp_path), "EXPERIMENTIQ_DUCKDB": str(untouched)},
        capture_output=True, text=True, timeout=300)
    assert result.returncode == 0, result.stderr
    for line in ("Build from scratch", "Build after one more day", "the same from scratch", "same answer"):
        assert line in result.stdout
    assert "NOT THE SAME" not in result.stdout
    assert list(tmp_path.iterdir()) == []


def test_it_refuses_to_fill_the_disk():
    result = subprocess.run(
        [sys.executable, ROOT / "scale_benchmark.py", "--users", "100000000000"], capture_output=True, text=True)
    assert result.returncode == 1 and "GB of disk space" in result.stderr
