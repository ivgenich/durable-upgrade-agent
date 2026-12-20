"""Helpers shared by the Docker- and Postgres-backed tests.

DDRA_REQUIRE_DOCKER=1 (set in CI) turns a missing Docker daemon into a test failure instead of a silent skip,
so a broken runner cannot report green while every sandbox, e2e and kill test was skipped.

DDRA_REAL_CASES=1 opts in to the tests marked `real`: they build the real cases, which fetches third-party
repositories from GitHub into the work dir. Without it they skip, so a plain `pytest` makes no network access.
"""

import json
import os
import shutil
import subprocess
from functools import cache
from pathlib import Path

import pytest

import ddra.pricing
from ddra.pricing import DEFAULT_PRICE_FILE
from ddra.storage.db import Conn

PRICE_FILE = Path(ddra.pricing.__file__).parent / DEFAULT_PRICE_FILE  # the one price file, as packaged

REQUIRE_DOCKER_ENV = "DDRA_REQUIRE_DOCKER"
REAL_CASES_ENV = "DDRA_REAL_CASES"
needs_real_cases = pytest.mark.skipif(
    os.environ.get(REAL_CASES_ENV) != "1", reason=f"real cases are opt-in (network): {REAL_CASES_ENV}=1"
)


@cache
def docker_ok() -> bool:
    """True when the docker CLI exists and `docker info` reaches a daemon. Checked once per process."""
    if shutil.which("docker") is None:
        return False
    try:
        proc = subprocess.run(["docker", "info"], capture_output=True, timeout=20, check=False)
    except OSError, subprocess.TimeoutExpired:
        return False
    return proc.returncode == 0


def docker_required() -> bool:
    return os.environ.get(REQUIRE_DOCKER_ENV) == "1"


def require_docker() -> None:
    """Skip the calling test without Docker, or fail it when DDRA_REQUIRE_DOCKER=1."""
    if docker_ok():
        return
    if docker_required():
        pytest.fail(f"Docker is not available and {REQUIRE_DOCKER_ENV}=1", pytrace=False)
    pytest.skip("Docker is not available")


def db_url(conn: Conn) -> str:
    """The URL of the database `conn` is connected to, for handing to a subprocess."""
    i = conn.info
    return f"postgresql://{i.user}:{i.password}@{i.host}:{i.port}/{i.dbname}"


def declared_bump_lock(name: str, package: str, version_range: str) -> str:
    """A lockfile that declares `package` without installing it, so `npm ci` stays offline while the workflow still
    reads a bump from base -> head lockfiles, as it does for a real Dependabot PR."""
    root = {"name": name, "version": "1.0.0", "devDependencies": {package: version_range}}
    return json.dumps({"name": name, "version": "1.0.0", "lockfileVersion": 3, "packages": {"": root}})


def as_before_migrations(conn: Conn) -> None:
    """Turn a migrated test database back into one from before numbered migrations: no schema_migrations table and
    nothing a migration after the baseline added (0002: the account column and two indexes; 0003: the waiting
    column and its index; 0004: three indexes, and the baseline's one-active-run index back in place)."""
    conn.execute("DROP INDEX IF EXISTS audit_events_no_run")
    conn.execute("DROP INDEX IF EXISTS audit_events_run_kind")
    conn.execute("DROP INDEX IF EXISTS repair_runs_one_active_per_pr_lower")
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS repair_runs_one_active_per_pr ON repair_runs (repo, pr_number)"
        " WHERE NOT terminal"
    )
    conn.execute("DROP INDEX IF EXISTS repair_runs_waiting")
    conn.execute("ALTER TABLE repair_runs DROP COLUMN IF EXISTS waiting")
    conn.execute("DROP INDEX IF EXISTS call_intents_updated")
    conn.execute("DROP INDEX IF EXISTS repair_runs_repo_lower")
    conn.execute("ALTER TABLE repair_runs DROP COLUMN IF EXISTS account_id")
    conn.execute("DROP TABLE schema_migrations")
