"""R3-09: webhook mode lists DDRA_REPOS at start and then every DDRA_WEBHOOK_CATCH_UP_S, so a run-starting delivery
that GitHub sent while the service was down still starts its run. The poller is the poll mode's own."""

import time
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

from ddra.app.main import create_app
from ddra.app.poller import Poller
from ddra.core.config import Settings
from ddra.core.update_bots import DEFAULT_UPDATE_BOTS
from ddra.github import poll_events
from ddra.github.client import GitHubClient
from ddra.storage import heartbeat, inbox
from ddra.storage.db import Conn, connect
from tests.app.test_service import StubEngine
from tests.fakes import FakeGitHub, github_state
from tests.helpers import db_url

pytestmark = pytest.mark.integration
REPO = "acme/widget"


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeGitHub:
    monkeypatch.setattr(github_state, "_EPOCH", datetime.now(UTC).replace(microsecond=0))
    gh = FakeGitHub()
    gh.seed_pr(REPO, number=4)  # its `opened` webhook was lost: no inbox row exists
    return gh


def _settings(conn: Conn, **extra: object) -> Settings:
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        database_url=db_url(conn),
        ingest="webhook",
        webhook_secret=SecretStr("s"),
        **extra,  # type: ignore[arg-type]
    )


def _app(settings: Settings, fake: FakeGitHub, engine: StubEngine) -> TestClient:
    app = create_app(
        settings,
        engine=engine,
        drain_interval_s=3600.0,
        sweeper=lambda _conn: None,
        poll_clients=lambda _cfg: lambda _repo: GitHubClient(fake.client()),
    )
    return TestClient(app)


@pytest.fixture
def started_before(conn: Conn) -> None:
    """The service first ran a day ago; the bump PR was opened while it was down."""
    heartbeat.beat(conn, version="ddra-8", ingest="webhook", started=True)
    conn.execute("UPDATE service_heartbeat SET first_started_at = now() - interval '1 day'")
    conn.commit()


@pytest.mark.usefixtures("started_before")
def test_a_lost_opened_delivery_still_starts_its_run(conn: Conn, fake: FakeGitHub) -> None:
    engine = StubEngine()
    with _app(_settings(conn, repos=REPO, webhook_catch_up_s=3600), fake, engine) as client:
        deadline = time.monotonic() + 5.0
        while not engine.started and time.monotonic() < deadline:
            time.sleep(0.05)
        assert engine.started == [f"ddra:v1:{REPO}:4:{fake.repo(REPO).pulls[4].head_sha}"]
        assert client.post("/webhooks/github", content=b"{}").status_code != 404  # webhooks still served
        poller = client.app.state.poller  # type: ignore[attr-defined]
        assert isinstance(poller, Poller)
        assert poller._interval_s == 3600  # the periodic pass, not only the one at start


@pytest.mark.usefixtures("started_before")
def test_a_delivery_seen_both_ways_starts_one_run(conn: Conn, fake: FakeGitHub) -> None:
    """The catch-up's synthetic `opened` and GitHub's own delivery of the same head (another delivery id)."""
    engine = StubEngine()
    with _app(_settings(conn, repos=REPO, webhook_catch_up_s=3600), fake, engine) as client:
        deadline = time.monotonic() + 5.0
        while not engine.started and time.monotonic() < deadline:
            time.sleep(0.05)
        pulls = GitHubClient(fake.client()).get(f"/repos/{REPO}/pulls", state="open")
        event = poll_events.from_open_pulls(REPO, pulls, bots=DEFAULT_UPDATE_BOTS)[0]
        with connect(db_url(conn)) as other:
            assert inbox.store(other, delivery_id="github-delivery-1", event=event.event, payload=event.payload)
        client.app.state.drainer.nudge()  # type: ignore[attr-defined]
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            done = conn.execute("SELECT processed_at FROM webhook_inbox WHERE delivery_id = 'github-delivery-1'")
            row = done.fetchone()
            conn.commit()
            if row and row[0] is not None:
                break
            time.sleep(0.05)
        assert row is not None
        assert row[0] is not None
    assert len(engine.started) == 1


def test_no_catch_up_without_repos_or_when_turned_off(conn: Conn, fake: FakeGitHub) -> None:
    for settings in (_settings(conn), _settings(conn, repos=REPO, webhook_catch_up_s=0)):
        engine = StubEngine()
        with _app(settings, fake, engine) as client:
            assert client.app.state.poller is None  # type: ignore[attr-defined]
            time.sleep(0.3)
        assert engine.started == []


def test_the_catch_up_interval_is_off_or_at_least_a_minute() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, webhook_catch_up_s=5)  # type: ignore[call-arg]
    assert Settings(_env_file=None).webhook_catch_up_s == 900  # type: ignore[call-arg]
