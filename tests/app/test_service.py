"""The service as one process at $0: signed deliveries in, runs and workflow starts out (stub engine, no DBOS)."""

import time
from collections.abc import Iterator
from dataclasses import dataclass, field

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from ddra.app.drainer import Drainer
from ddra.app.main import create_app
from ddra.core.config import Settings
from ddra.core.states import State
from ddra.storage import runs
from ddra.storage.db import Conn
from tests.fakes import FakeGitHub
from tests.fakes.webhooks import Delivery

pytestmark = pytest.mark.integration
SECRET = "whsec"


@dataclass
class StubEngine:
    started: list[str] = field(default_factory=list)
    woken: list[str] = field(default_factory=list)
    launched: bool = False
    statuses: dict[str, str] = field(default_factory=dict)

    def status(self, run_id: str) -> str | None:
        return self.statuses.get(run_id)

    def launch(self) -> None:
        self.launched = True

    def start(self, run_id: str) -> None:
        self.started.append(run_id)

    def wake(self, run_id: str) -> None:
        self.woken.append(run_id)

    def shutdown(self) -> None:
        self.launched = False


@dataclass
class Service:
    client: TestClient
    engine: StubEngine
    drainer: Drainer


def _db_url(conn: Conn) -> str:
    i = conn.info
    return f"postgresql://{i.user}:{i.password}@{i.host}:{i.port}/{i.dbname}"


@pytest.fixture
def service(conn: Conn) -> Iterator[Service]:
    engine = StubEngine()
    settings = Settings(
        database_url=_db_url(conn), webhook_secret=SecretStr(SECRET), repos="acme/widget", webhook_catch_up_s=0
    )
    app = create_app(settings, engine=engine, drain_interval_s=60.0, sweeper=lambda _conn: None)
    with TestClient(app) as client:
        assert engine.launched
        yield Service(client, engine, app.state.drainer)
    assert not engine.launched


@pytest.fixture
def opened() -> Delivery:
    gh = FakeGitHub(webhook_secret=SECRET)
    pr = gh.seed_pr("acme/widget", number=7)
    return gh.webhooks.pull_request(gh.repo("acme/widget"), pr, "opened")


def _post(service: Service, d: Delivery, headers: dict[str, str] | None = None) -> int:
    return service.client.post("/webhooks/github", content=d.body, headers=headers or d.headers).status_code


def _started(service: Service) -> list[str]:
    """Drain, then wait out a nudged background pass that may hold the row (SKIP LOCKED) and start it itself."""
    service.drainer.run_once()
    deadline = time.monotonic() + 5.0
    while not service.engine.started and time.monotonic() < deadline:
        time.sleep(0.05)
    service.drainer.run_once()
    return service.engine.started


def _count(conn: Conn, table: str) -> object:
    row = conn.execute(f"SELECT count(*) FROM {table}").fetchone()  # noqa: S608 - fixed table names
    conn.commit()
    return row[0] if row else None


def test_a_dependabot_pr_opened_makes_one_run_and_one_start(service: Service, conn: Conn, opened: Delivery) -> None:
    assert _post(service, opened) == 202
    head = opened.payload()["pull_request"]["head"]["sha"]
    assert _started(service) == [f"ddra:v1:acme/widget:7:{head}"]
    assert _count(conn, "repair_runs") == 1


def test_a_webhook_for_a_repo_not_on_the_allowlist_starts_nothing(service: Service, conn: Conn) -> None:
    gh = FakeGitHub(webhook_secret=SECRET)
    pr = gh.seed_pr("acme/secret", number=7)
    assert _post(service, gh.webhooks.pull_request(gh.repo("acme/secret"), pr, "opened")) == 202  # stored ...
    assert _started(service) == []  # ... and refused when processed (by this pass or the nudged one)
    processed = conn.execute("SELECT count(*) FROM webhook_inbox WHERE processed_at IS NOT NULL").fetchone()
    conn.commit()
    assert processed == (1,)
    assert _count(conn, "repair_runs") == 0


def test_the_same_delivery_twice_is_one_run(service: Service, conn: Conn, opened: Delivery) -> None:
    assert _post(service, opened) == 202
    assert service.client.post("/webhooks/github", content=opened.body, headers=opened.headers).json() == {
        "stored": False
    }
    assert len(_started(service)) == 1
    assert (_count(conn, "webhook_inbox"), _count(conn, "repair_runs")) == (1, 1)


def test_a_bad_signature_is_401_and_nothing_is_stored(service: Service, conn: Conn, opened: Delivery) -> None:
    forged = opened.headers | {"X-Hub-Signature-256": "sha256=" + "0" * 64}
    assert _post(service, opened, forged) == 401
    service.drainer.run_once()
    assert service.engine.started == []
    assert (_count(conn, "webhook_inbox"), _count(conn, "repair_runs")) == (0, 0)


def test_a_stored_delivery_nudges_the_drain_loop_without_waiting_for_the_tick(
    service: Service, opened: Delivery
) -> None:
    assert _post(service, opened) == 202
    deadline = time.monotonic() + 5.0  # the periodic tick is 60 s here, so only the nudge can be this quick
    while not service.engine.started and time.monotonic() < deadline:
        time.sleep(0.05)
    assert len(service.engine.started) == 1


def test_resume_marks_dead_workflows_failed_and_starts_the_rest(conn: Conn) -> None:
    dead = runs.create(conn, repo="acme/widget", pr_number=11, head_sha="d1", base_sha="b")
    fresh = runs.create(conn, repo="acme/widget", pr_number=12, head_sha="f1", base_sha="b")
    assert dead is not None
    assert fresh is not None
    conn.commit()
    engine = StubEngine(statuses={dead.run_id: "ERROR"})
    cleaned: list[str] = []
    drainer = Drainer(_db_url(conn), engine, cleanup=cleaned.append)
    assert drainer.resume_active() == 1
    assert engine.started == [fresh.run_id]
    assert cleaned == [dead.run_id]
    ended = runs.get(conn, dead.run_id)
    assert ended is not None
    assert ended.state is State.FAILED
    # the PR is free again
    assert runs.create(conn, repo="acme/widget", pr_number=11, head_sha="d2", base_sha="b") is not None
