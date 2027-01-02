"""An API with a small warehouse of its own, for the dashboard's tests.

Playwright starts and stops it (see playwright.config.ts). Everything it writes goes to
a temporary folder, and it uses none of the optional services, so it can't touch your
data or your running programs.

    python tests/backend.py <port> <users>
"""
import os
import signal
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def main(port: int, n_users: int) -> None:
    signal.signal(signal.SIGTERM, lambda *_: sys.exit())    # so that the folder gets deleted
    with tempfile.TemporaryDirectory(prefix="experimentiq-dashboard-") as folder:
        # config.py and dbt read these once, so they have to be set before the imports.
        os.environ |= {
            "EXPERIMENTIQ_DUCKDB": f"{folder}/test.duckdb",
            "EXPERIMENTIQ_MLFLOW_URL": "",
            "EXPERIMENTIQ_REDIS_URL": "redis://127.0.0.1:1",
            "EXPERIMENTIQ_KAFKA_BOOTSTRAP": "",
            "DBT_TARGET_PATH": f"{folder}/target",
            "DBT_LOG_PATH": f"{folder}/logs",
        }
        sys.path.insert(0, str(ROOT))
        import uvicorn

        import cli
        from dbt_build import run_dbt_build

        cli.seed(n_users=n_users)
        run_dbt_build()
        uvicorn.run("api.main:app", port=port, log_level="warning")


if __name__ == "__main__":
    main(port=int(sys.argv[1]), n_users=int(sys.argv[2]))
