"""GET /healthz and GET /metrics on the running app (stub engine, real Postgres), and the start-up refusal of a
second instance in the same process."""

import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass

import psycopg
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from ddra.app.instance_lock import InstanceLockHeldError
from ddra.app.main import create_app
from ddra.app.ops_state import OpsState
from ddra.core.config import Settings
from ddra.storage import inbox, runs
from ddra.storage.db import Conn
from tests.app.test_service import SECRET, StubEngine
from tests.helpers import db_url

pytestmark = pytest.mark.integration


@dataclass
class Served:
    client: TestClient
    ops: OpsState
    lost: list[str]
    fired: threading.Event


def _settings(conn: Conn) -> Settings:
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        database_url=db_url(conn),
        webhook_secret=SecretStr(SECRET),
        webhook_catch_up_s=0,
        budget_usd_per_day=5.0,
    )


@pytest.fixture
def served(conn: Conn) -> Iterator[Served]:
    lost: list[str] = []
    fired = threading.Event()

    def on_lost(message: str) -> None:
        lost.append(message)
        fired.set()

    app = create_app(
        _settings(conn), engine=StubEngine(), sweeper=lambda _c: None, on_lock_lost=on_lost, lock_watch_s=0.05
    )
    with TestClient(app) as client:
        yield Served(client, app.state.ops, lost, fired)


def test_healthz_is_200_with_every_check_named(served: Served) -> None:
    r = served.client.get("/healthz")
    assert r.status_code == 200
    assert r.json() == {
        "status": "ok",
        "failing": [],
        "checks": {
            "database": "ok",
            "instance_lock": "ok",
            "drain_loop": "ok",
            "poll_loop": "off",
            "sandbox_runtime": "off",
        },
    }


def test_metrics_carry_the_listed_names_and_no_secret_or_repo(served: Served, conn: Conn) -> None:
    inbox.store(conn, delivery_id="d-1", event="ping", payload={"zen": "x"})
    assert runs.create(conn, repo="acme/widget", pr_number=7, head_sha="a" * 40, base_sha="b" * 40) is not None
    conn.commit()
    r = served.client.get("/metrics")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/plain; version=0.0.4")
    text = r.text
    for name in (
        'ddra_runs_active{state="RECEIVED"} 1',
        'ddra_runs_ended_24h{state="FAILED"} 0',
        "ddra_runs_started_total 1",
        "ddra_runs_ended_total 0",
        "ddra_spend_usd_24h 0",
        "ddra_daily_cap_usd 5",
        "ddra_heartbeat_age_seconds ",
        "ddra_last_delivery_age_seconds ",
        "ddra_drain_pass_age_seconds ",
        "ddra_sandbox_slots_in_use 0",
        "ddra_sandbox_slots 1",
        "process_start_time_seconds ",
        "ddra_database_up 1",
    ):
        assert name in text, name
    assert "ddra_inbox_unprocessed " in text
    assert "ddra_poll_pass_age_seconds" not in text  # no poller in this mode
    password = conn.info.password
    for leaked in (SECRET, "acme", "widget", "postgresql://", password):
        assert leaked not in text
        assert leaked not in served.client.get("/healthz").text


def test_neither_endpoint_needs_the_webhook_secret(served: Served) -> None:
    assert served.client.get("/healthz", headers={}).status_code == 200
    assert served.client.get("/metrics", headers={}).status_code == 200


def test_a_lost_lock_is_503_naming_it_and_asks_the_process_to_stop(served: Served, conn: Conn) -> None:
    assert served.ops.lock is not None
    with psycopg.connect(db_url(conn), autocommit=True) as admin:
        admin.execute("SELECT pg_terminate_backend(%s)", (served.ops.lock.backend_pid,))
    assert served.fired.wait(5.0)  # in the real service this is hard_exit.die
    r = served.client.get("/healthz")
    assert r.status_code == 503
    assert r.json()["failing"] == ["instance_lock"]
    assert r.json()["checks"]["instance_lock"] == "not held"


def test_a_stalled_drain_loop_is_503(served: Served) -> None:
    served.ops.drainer.last_pass_at = time.monotonic() - 1000
    r = served.client.get("/healthz")
    assert r.status_code == 503
    assert r.json()["failing"] == ["drain_loop"]


def test_a_second_app_on_the_same_database_refuses_before_any_work(served: Served, conn: Conn) -> None:
    second = StubEngine()
    app = create_app(_settings(conn), engine=second, sweeper=lambda _c: pytest.fail("swept"))
    with pytest.raises(InstanceLockHeldError, match="refusing to start a second one"), TestClient(app):
        pass
    assert not second.launched
    assert app.state.drainer.last_pass_at is None  # the drain loop never started
    assert served.client.get("/healthz").status_code == 200  # the running one is untouched
