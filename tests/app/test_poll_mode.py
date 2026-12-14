"""ddra-serve with DDRA_INGEST=poll: the catch-up poll at start makes the run, no webhook endpoint, a heartbeat row."""

import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from ddra.app.main import create_app
from ddra.core.config import Settings
from ddra.github.client import GitHubClient
from ddra.storage import heartbeat
from ddra.storage.db import Conn
from ddra.workflows.dbos_setup import APPLICATION_VERSION
from tests.app.test_service import StubEngine
from tests.fakes import FakeGitHub, github_state
from tests.helpers import db_url

pytestmark = pytest.mark.integration
REPO = "acme/widget"


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeGitHub:
    monkeypatch.setattr(github_state, "_EPOCH", datetime.now(UTC).replace(microsecond=0))
    gh = FakeGitHub()
    gh.seed_pr(REPO, number=4)
    return gh


@pytest.fixture
def served(conn: Conn, fake: FakeGitHub) -> Iterator[tuple[TestClient, StubEngine]]:
    # The service first ran a day ago; the Mac then slept while the bump PR was opened.
    heartbeat.beat(conn, version="ddra-5", ingest="poll", started=True)
    conn.execute("UPDATE service_heartbeat SET first_started_at = now() - interval '1 day'")
    conn.commit()
    engine = StubEngine()
    settings = Settings(database_url=db_url(conn), ingest="poll", repos=REPO, poll_s=3600)
    app = create_app(
        settings,
        engine=engine,
        drain_interval_s=3600.0,  # neither loop's timer fires during the test: only the start-up passes count
        sweeper=lambda _conn: None,
        poll_clients=lambda _cfg: lambda _repo: GitHubClient(fake.client()),
    )
    with TestClient(app) as client:
        yield client, engine


def test_the_catch_up_poll_at_start_starts_the_open_bump_pr(
    served: tuple[TestClient, StubEngine], fake: FakeGitHub
) -> None:
    _client, engine = served
    deadline = time.monotonic() + 5.0
    while not engine.started and time.monotonic() < deadline:
        time.sleep(0.05)
    assert engine.started == [f"ddra:v1:{REPO}:4:{fake.repo(REPO).pulls[4].head_sha}"]


def test_poll_mode_serves_no_webhook_endpoint(served: tuple[TestClient, StubEngine]) -> None:
    client, _engine = served
    assert client.post("/webhooks/github", content=b"{}").status_code == 404


def test_the_service_writes_its_heartbeat_at_start(served: tuple[TestClient, StubEngine], conn: Conn) -> None:
    beat = heartbeat.last(conn)
    assert beat is not None
    assert (beat.version, beat.ingest) == (APPLICATION_VERSION, "poll")
    assert beat.age_s < 60


def test_the_service_starts_while_docker_is_down(conn: Conn, fake: FakeGitHub) -> None:
    """Docker Desktop starts on demand: the start-up leftover sweep failing must not stop the service."""

    def docker_down(_conn: Conn) -> None:
        raise RuntimeError("docker ps -aq failed: Cannot connect to the Docker daemon")

    engine = StubEngine()
    settings = Settings(database_url=db_url(conn), ingest="poll", repos=REPO, poll_s=3600)
    app = create_app(
        settings,
        engine=engine,
        drain_interval_s=3600.0,
        sweeper=docker_down,
        poll_clients=lambda _cfg: lambda _repo: GitHubClient(fake.client()),
    )
    with TestClient(app):
        assert engine.launched


def test_the_age_limit_setting_reaches_the_poller(conn: Conn, fake: FakeGitHub) -> None:
    """DDRA_POLL_START_MAX_AGE_H: with a 1-hour limit, a bump PR opened 2 hours ago gets no run at start."""
    heartbeat.beat(conn, version="ddra-5", ingest="poll", started=True)
    conn.execute("UPDATE service_heartbeat SET first_started_at = now() - interval '1 day'")
    conn.commit()
    fake.repo(REPO).pulls[4].created_at = (datetime.now(UTC) - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    engine = StubEngine()
    settings = Settings(database_url=db_url(conn), ingest="poll", repos=REPO, poll_s=3600, poll_start_max_age_h=1)
    app = create_app(
        settings,
        engine=engine,
        drain_interval_s=3600.0,
        sweeper=lambda _conn: None,
        poll_clients=lambda _cfg: lambda _repo: GitHubClient(fake.client()),
    )
    with TestClient(app):
        time.sleep(0.5)
    assert engine.started == []
