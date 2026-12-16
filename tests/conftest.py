import os
import uuid
from collections.abc import Iterator

import psycopg
import pytest

from ddra.sandbox import docker_host
from ddra.storage.db import apply_schema

ADMIN_URL = os.environ.get("DDRA_TEST_DATABASE_URL")
# Fixture repos are data: some hold their own test files (a Python project's tests/test_*.py) that only ever run
# inside the sandbox, with that project's dependencies. pytest must not collect them here.
collect_ignore = ["fixtures"]


def pytest_configure(config: pytest.Config) -> None:
    """DDRA_SANDBOX_RUNTIME=runsc runs the sandbox and e2e tests' check containers under gVisor, as the service
    would (docs/LINUX.md). Unset: runc, Docker's default."""
    runtime = os.environ.get("DDRA_SANDBOX_RUNTIME", "").strip()
    if runtime == "runsc":
        docker_host.configure(runtime="runsc")
    elif runtime not in ("", "runc"):
        raise pytest.UsageError(f"DDRA_SANDBOX_RUNTIME must be runc or runsc, not {runtime!r}")


@pytest.fixture
def conn() -> Iterator[psycopg.Connection[tuple[object, ...]]]:
    """A fresh, throwaway database per test, with the schema applied."""
    if not ADMIN_URL:
        pytest.skip("DDRA_TEST_DATABASE_URL not set")
    name = f"ddra_test_{uuid.uuid4().hex[:10]}"
    with psycopg.connect(ADMIN_URL, autocommit=True) as admin:
        admin.execute(f'CREATE DATABASE "{name}"')
    url = ADMIN_URL.rsplit("/", 1)[0] + f"/{name}"
    try:
        with psycopg.connect(url) as c:
            apply_schema(c)
            yield c
    finally:
        with psycopg.connect(ADMIN_URL, autocommit=True) as admin:
            admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
