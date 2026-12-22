"""ddra-serve with DDRA_STATUS_CHECK: off (the default) makes no check call; on shows the run's check; our own check's
webhook wakes no run."""

import json
import time
from contextlib import AbstractContextManager

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr

from ddra.app import status_check_loop
from ddra.app.main import create_app
from ddra.core.config import Settings
from ddra.github.client import GitHubClient
from ddra.github.own_checks import NAME
from ddra.storage import inbox, runs
from ddra.storage.db import Conn
from tests.app.test_service import StubEngine
from tests.fakes import FakeGitHub
from tests.fakes.ci_state import CI_APP, OWN_APP
from tests.helpers import db_url

pytestmark = pytest.mark.integration
REPO = "acme/widget"


@pytest.fixture(autouse=True)
def quick(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(status_check_loop.StatusCheckLoop.__init__, "__defaults__", (0.05,))


@pytest.fixture
def fake(conn: Conn) -> FakeGitHub:
    gh = FakeGitHub()
    head = gh.seed_pr(REPO, number=7).head_sha
    assert runs.create(conn, repo=REPO, pr_number=7, head_sha=head, base_sha="base") is not None
    conn.commit()
    return gh


def _app(conn: Conn, fake: FakeGitHub, engine: StubEngine, **settings: bool) -> FastAPI:
    cfg = Settings(
        database_url=db_url(conn),
        webhook_secret=SecretStr("whsec"),
        repos=REPO,
        webhook_catch_up_s=0,
        github_app_id=OWN_APP,
        **settings,  # type: ignore[arg-type]
    )
    return create_app(
        cfg,
        engine=engine,
        drain_interval_s=60.0,
        sweeper=lambda _conn: None,
        poll_clients=lambda _cfg: lambda _repo: GitHubClient(fake.client()),
    )


def _served(app: FastAPI) -> AbstractContextManager[TestClient]:
    return TestClient(app)


def _written(fake: FakeGitHub, wait_s: float) -> bool:
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline:
        if fake.journal.writes_of("check_create"):
            return True
        time.sleep(0.02)
    return False


def test_off_by_default_means_no_github_call(conn: Conn, fake: FakeGitHub) -> None:
    with _served(_app(conn, fake, StubEngine())):
        assert not _written(fake, 1.0)  # 20 intervals of the loop, were it there
    assert fake.journal.requests == []


def test_on_writes_the_runs_check(conn: Conn, fake: FakeGitHub) -> None:
    with _served(_app(conn, fake, StubEngine(), status_check=True)):
        assert _written(fake, 10.0)
    (check,) = [c for c in fake.repo(REPO).check_runs[fake.repo(REPO).pulls[7].head_sha] if c.app_id == OWN_APP]
    assert check.status == "queued"


@pytest.mark.parametrize(
    ("app_id", "name", "wakes"), [(OWN_APP, NAME, 0), (OWN_APP, "unit tests", 1), (CI_APP, NAME, 1)]
)
def test_the_webhook_of_our_own_check_wakes_and_starts_nothing(
    conn: Conn, fake: FakeGitHub, app_id: int, name: str, wakes: int
) -> None:
    head = fake.repo(REPO).pulls[7].head_sha
    check = {"id": 5, "name": name, "head_sha": head, "app": {"id": app_id}, "pull_requests": [{"number": 7}]}
    payload = {"action": "rerequested", "check_run": check, "repository": {"full_name": REPO}}
    engine = StubEngine()
    app = _app(conn, fake, engine, status_check=True)
    with _served(app):
        started = list(engine.started)  # the start-up resume pass starts the seeded run
        inbox.store(conn, delivery_id="d1", event="check_run", payload=json.loads(json.dumps(payload)))
        conn.commit()
        app.state.drainer.run_once()
        assert len(engine.woken) == wakes
        assert engine.started == started


@pytest.mark.parametrize(("status_check", "wakes"), [(False, 1), (True, 0)])
def test_a_suite_of_our_app_is_ignored_only_while_the_setting_is_on(
    conn: Conn, fake: FakeGitHub, status_check: bool, wakes: int
) -> None:
    """A shared App may run CI too: with the setting off, its suites wake a run as any other App's do."""
    head = fake.repo(REPO).pulls[7].head_sha
    suite = {
        "id": 5,
        "head_sha": head,
        "conclusion": "failure",
        "app": {"id": OWN_APP},
        "pull_requests": [{"number": 7}],
    }
    payload = {"action": "completed", "check_suite": suite, "repository": {"full_name": REPO}}
    engine = StubEngine()
    app = _app(conn, fake, engine, status_check=status_check)
    with _served(app):
        inbox.store(conn, delivery_id="d1", event="check_suite", payload=payload)
        conn.commit()
        app.state.drainer.run_once()
        assert len(engine.woken) == wakes
