import json
import os
import shutil
import subprocess
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

import psycopg
import pytest

from tests.conftest import ADMIN_URL
from tests.faults.conftest import fake_url as done_fake  # noqa: F401  two fixtures: a fake GitHub each
from tests.faults.conftest import fake_url as flight_fake  # noqa: F401
from tests.upgrade import releases
from tests.upgrade.release_code import Code, install, this_tree

CONTAINER = os.environ.get("DDRA_TEST_PG_CONTAINER", "ddra-spike-pg")

_used: list[str] = []  # what the log says at the end: which releases this session installed


def pytest_terminal_summary(terminalreporter: pytest.TerminalReporter) -> None:
    for line in _used:
        terminalreporter.write_line(line)


@dataclass(frozen=True)
class Seeded:
    """A database the old release made, and the run it left in flight (tests/upgrade/old_seed.py)."""

    old: Code
    url: str
    fake_url: str  # the fake GitHub of the run in flight
    work: Path
    ids: dict[str, str]

    @property
    def flight(self) -> str:
        return self.ids["flight"]


@pytest.fixture(scope="session")
def release(tmp_path_factory: pytest.TempPathFactory) -> Callable[[str], Code]:
    """A release's code by its tag, or "last" for the last release; installed once per session."""
    installed: dict[str, Code] = {}

    def get(tag: str) -> Code:
        if tag == "last":
            tag = releases.last_release()
            if (line := f"last release: {tag}") not in _used:
                _used.append(line)
        if tag not in installed:
            _used.append(f"installed release {tag}")
            installed[tag] = install(tag, tmp_path_factory.mktemp(f"release-{tag}"))
        return installed[tag]

    return get


@pytest.fixture
def new_db(blank_db: str) -> Iterator[Callable[[], str]]:
    """More empty databases next to blank_db, dropped after the test."""
    made: list[str] = []

    def make() -> str:
        name = f"ddra_test_{uuid.uuid4().hex[:10]}"
        made.append(name)
        with psycopg.connect(ADMIN_URL or "", autocommit=True) as admin:
            admin.execute(f'CREATE DATABASE "{name}"')
        return blank_db.rsplit("/", 1)[0] + f"/{name}"

    yield make
    with psycopg.connect(ADMIN_URL or "", autocommit=True) as admin:
        for name in made:
            admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


@pytest.fixture
def seed(
    blank_db: str,
    done_fake: str,  # noqa: F811
    flight_fake: str,  # noqa: F811
    tmp_path: Path,
) -> Callable[[Code], Seeded]:
    """Migrate an empty database with the old release's code, then fill it with the same code."""

    def fill(old: Code) -> Seeded:
        code, out = old.migrate(blank_db)
        assert code == 0, out
        work = tmp_path / "runs"
        ids = json.loads(old.script("old_seed.py", blank_db, done_fake, flight_fake, str(work)))
        return Seeded(old, blank_db, flight_fake, work, ids)

    return fill


@pytest.fixture
def pg_container() -> str:
    """The Postgres container pg_dump and pg_restore run in (CI sets DDRA_TEST_PG_CONTAINER)."""
    if shutil.which("docker") is None:
        pytest.skip("docker CLI not found")
    if subprocess.run(["docker", "inspect", CONTAINER], capture_output=True, check=False).returncode != 0:
        pytest.skip(f"Postgres container {CONTAINER!r} not found: set DDRA_TEST_PG_CONTAINER")
    return CONTAINER


@pytest.fixture
def tree() -> Code:
    return this_tree()
