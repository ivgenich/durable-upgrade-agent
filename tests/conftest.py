import os
import uuid
from collections.abc import Iterator
from typing import NoReturn

import psycopg
import pytest

from ddra.app import serve
from ddra.sandbox import docker_host
from ddra.storage.migrate import migrate

ADMIN_URL = os.environ.get("DDRA_TEST_DATABASE_URL")
# Fixture repos are data: some hold their own test files (a Python project's tests/test_*.py) that only ever run
# inside the sandbox, with that project's dependencies. pytest must not collect them here.
collect_ignore = ["fixtures"]


def _no_hard_exit(code: int) -> NoReturn:
    raise SystemExit(code)


def pytest_configure(config: pytest.Config) -> None:
    """DDRA_SANDBOX_RUNTIME=runsc runs the sandbox and e2e tests' check containers under gVisor, as the service
    would (docs/LINUX.md). Unset: runc, Docker's default.

    The `ddra-serve` command ends with `os._exit` (app/serve.py). In a test that calls the command, that would end
    pytest at once with exit code 0 and no summary, so here it is a SystemExit."""
    serve._exit = _no_hard_exit
    runtime = os.environ.get("DDRA_SANDBOX_RUNTIME", "").strip()
    if runtime == "runsc":
        docker_host.configure(runtime="runsc")
    elif runtime not in ("", "runc"):
        raise pytest.UsageError(f"DDRA_SANDBOX_RUNTIME must be runc or runsc, not {runtime!r}")


@pytest.fixture
def blank_db() -> Iterator[str]:
    """The URL of a fresh, empty, throwaway database (no schema), dropped after the test."""
    if not ADMIN_URL:
        pytest.skip("DDRA_TEST_DATABASE_URL not set")
    name = f"ddra_test_{uuid.uuid4().hex[:10]}"
    with psycopg.connect(ADMIN_URL, autocommit=True) as admin:
        admin.execute(f'CREATE DATABASE "{name}"')
    try:
        yield ADMIN_URL.rsplit("/", 1)[0] + f"/{name}"
    finally:
        with psycopg.connect(ADMIN_URL, autocommit=True) as admin:
            admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


@pytest.fixture
def conn(blank_db: str) -> Iterator[psycopg.Connection[tuple[object, ...]]]:
    """A fresh, throwaway database per test, with the migrations applied."""
    with psycopg.connect(blank_db) as c:
        migrate(c)
        yield c
