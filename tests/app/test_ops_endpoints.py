"""GET /healthz and GET /metrics on the running app (stub engine, real Postgres), and the start-up refusal of a
second instance in the same process."""

import re
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import psycopg
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr

from ddra.app import health_probe, metrics, ops_routes, ops_state
from ddra.app.instance_lock import InstanceLockHeldError
from ddra.app.main import create_app
from ddra.app.ops_state import OpsState
from ddra.app.poller import Clients
from ddra.app.single_flight import SingleFlight
from ddra.core import version
from ddra.core.config import Settings
from ddra.core.outside_calls import Calls
from ddra.core.repo_settings import RepoPolicy
from ddra.core.states import State
from ddra.offhost import status as offhost_status
from ddra.storage import admission, gate_events, inbox, run_window, runs
from ddra.storage.db import Conn
from tests.app.test_service import SECRET, StubEngine
from tests.fakes import FakeGitHub
from tests.helpers import db_url

pytestmark = pytest.mark.integration
LABELS = (
    r'state="[A-Z_]+"|reason="[a-z_]+"|(quantile="[0-9.]+",)?until="[a-z]+"|code="[a-z_]+",outcome="[a-z]+"'
    r'|kind="[a-z_]+"|cap="[a-z]+"|version="[0-9a-z.+]+"'
)
SAMPLE = re.compile(rf"[a-z0-9_]+(\{{({LABELS})\}})? -?[0-9.e+]+")


@dataclass
class Served:
    client: TestClient
    ops: OpsState
    routes: ops_routes.Ops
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
def served(conn: Conn, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Served]:
    monkeypatch.setenv("DDRA_BACKUP_DIR", str(tmp_path))  # no off-host record there: "not configured"
    lost: list[str] = []
    fired = threading.Event()

    def on_lost(message: str) -> None:
        lost.append(message)
        fired.set()

    app = create_app(
        _settings(conn), engine=StubEngine(), sweeper=lambda _c: None, on_lock_lost=on_lost, lock_watch_s=0.05
    )
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        yield Served(client, app.state.ops, app.dependency_overrides[ops_routes.get_ops](), lost, fired)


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
        "offhost_backup": offhost_status.NOT_CONFIGURED,
        "warnings": [f"offhost_backup: {offhost_status.NOT_CONFIGURED}"],
    }


def test_healthz_and_metrics_show_a_good_off_host_copy(served: Served, tmp_path: Path) -> None:
    offhost_status.record_ok(tmp_path, name="ddra-x.dump.enc", size=10, sha256="ab", now=time.time() - 3600)
    served.routes.health_cache = SingleFlight(served.routes._health, 0.0)
    served.routes.metrics_cache = SingleFlight(served.routes._metrics_text, 0.0)
    r = served.client.get("/healthz")
    assert r.status_code == 200
    assert (r.json()["offhost_backup"], r.json()["warnings"]) == ("ok, last good copy 1 h ago", [])
    text = served.client.get("/metrics").text
    assert "ddra_backup_offhost_configured 1" in text
    assert "ddra_backup_offhost_last_ok_timestamp_seconds " in text


@pytest.mark.parametrize(
    "record",
    [
        '{"configured": true, "last_ok": {"at_ts": NaN}}',
        '{"configured": true, "last_ok": {"at_ts": -1e300}}',
        "[" * 50_000,
    ],
)
def test_a_broken_off_host_record_never_breaks_healthz_or_metrics(served: Served, tmp_path: Path, record: str) -> None:
    offhost_status.path(tmp_path).write_text(record)
    served.routes.health_cache = SingleFlight(served.routes._health, 0.0)
    served.routes.metrics_cache = SingleFlight(served.routes._metrics_text, 0.0)
    r = served.client.get("/healthz")
    assert r.status_code == 200
    assert r.json()["failing"] == []
    assert served.client.get("/metrics").status_code == 200


def test_a_stale_off_host_copy_warns_but_never_fails_healthz(served: Served, tmp_path: Path) -> None:
    offhost_status.record_ok(tmp_path, name="ddra-x.dump.enc", size=10, sha256="ab", now=time.time() - 40 * 3600)
    served.routes.health_cache = SingleFlight(served.routes._health, 0.0)
    r = served.client.get("/healthz")
    assert r.status_code == 200
    assert r.json()["failing"] == []
    assert r.json()["warnings"] == ["offhost_backup: last good off-host backup copy is 40 h old (limit 36 h)"]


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
        "ddra_repo_settings_self_owned 0",
        'ddra_gate_findings_total{code="protected_path",outcome="blocked"} 0',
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
    health_text = served.client.get("/healthz").text
    i = conn.info
    secrets = [SECRET, "acme/widget", "postgresql://", db_url(conn), f"{i.user}:{i.password}@"]
    # Names and HELP texts are constants in the code. A short password such as the README's `ddra` is a substring
    # of every metric name, so the bare password is checked only where it cannot be part of that fixed text.
    fixed = "\n".join(line.split(" ", 1)[0] if not line.startswith("#") else line for line in text.splitlines())
    if i.password and i.password not in fixed:
        secrets.append(i.password)
    for line in text.splitlines():  # every sample: a fixed name, at most a run-state or finding-code label, a number
        assert line.startswith("#") or SAMPLE.fullmatch(line), line
    for leaked in secrets:
        assert leaked not in text, leaked
        assert leaked not in health_text, leaked


def test_a_run_held_by_the_daily_cap_shows_in_the_metrics_and_starts_with_room(served: Served, conn: Conn) -> None:
    """The service's own wiring (app/main.py): its cap of $5 is spent, so its drain pass holds the waiting run."""
    paid = runs.create(conn, repo="acme/widget", pr_number=1, head_sha="h1", base_sha="b")
    held = runs.create(conn, repo="acme/widget", pr_number=2, head_sha="h2", base_sha="b", waiting=True)
    assert paid is not None
    assert held is not None
    runs.transition(conn, paid.run_id, State.CANCELLED, reason="pr_not_open")
    conn.execute(
        "INSERT INTO usage_records (call_key, request_id, run_id, model, input_tokens, output_tokens, usd,"
        " pricing_version) VALUES ('k', 'r', %s, 'm', 0, 0, 5, 'v')",
        (paid.run_id,),
    )
    conn.commit()
    app = cast(FastAPI, served.client.app)
    listed = RepoPolicy.from_repo_list(("acme/widget",), "approve_first")
    app.state.drainer._allowed = listed.allows  # the fixture lists no repo
    app.state.drainer.run_once()
    served.routes.metrics_cache = SingleFlight(served.routes._metrics_text, 0.0)
    text = served.client.get("/metrics").text
    assert 'ddra_runs_held_by_cap{cap="all"} 1' in text
    assert 'ddra_runs_held_by_cap{cap="repo"} 0' in text
    assert "ddra_runs_waiting 1" in text
    conn.execute("UPDATE usage_records SET created_at = now() - interval '25 hours'")
    conn.commit()
    app.state.drainer.run_once()
    assert not admission.is_waiting(conn, held.run_id)
    assert 'ddra_runs_held_by_cap{cap="all"} 0' in served.client.get("/metrics").text


def test_a_run_the_gates_stopped_shows_in_the_metrics(served: Served, conn: Conn) -> None:
    run = runs.create(conn, repo="acme/widget", pr_number=7, head_sha="a" * 40, base_sha="b" * 40)
    assert run is not None
    runs.transition(conn, run.run_id, State.PREFLIGHT)
    found = ["install_script", "missing_integrity"]
    runs.transition(conn, run.run_id, State.NEEDS_HUMAN, reason=found[0], data={"findings": found})
    conn.commit()
    text = served.client.get("/metrics").text
    assert "# TYPE ddra_gate_findings_total counter\n" in text
    for code in found:
        assert f'ddra_gate_findings_total{{code="{code}",outcome="blocked"}} 1\n' in text


def test_a_failed_read_of_the_run_times_leaves_out_only_those_metrics(
    served: Served, conn: Conn, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    served.routes.metrics_cache = SingleFlight(served.routes._metrics_text, 0.0)
    _blocked(conn)
    text = served.client.get("/metrics").text
    assert 'ddra_runs_ended_by_reason_24h{reason="install_script"} 1\n' in text
    assert 'ddra_run_duration_runs_24h{until="end"} 1\n' in text
    monkeypatch.setattr(run_window, "proposed", lambda c, _w: c.execute("SELECT 1/0").fetchall())
    text = served.client.get("/metrics").text
    assert "ddra_runs_ended_by_reason_24h" not in text
    assert "ddra_run_duration" not in text
    assert "run reasons and times left out of /metrics: DivisionByZero" in caplog.text
    assert 'ddra_runs_ended_24h{state="NEEDS_HUMAN"} 1\n' in text
    assert "ddra_database_up 1\n" in text


@pytest.mark.parametrize("path", ["/docs", "/docs/oauth2-redirect", "/redoc", "/openapi.json"])
def test_the_api_docs_are_off(served: Served, path: str) -> None:
    assert served.client.get(path).status_code == 404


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
    with pytest.raises(InstanceLockHeldError, match="refusing to start a second ddra-serve"), TestClient(app):
        pass
    assert not second.launched
    assert app.state.drainer.last_pass_at is None  # the drain loop never started
    assert served.client.get("/healthz").status_code == 200  # the running one is untouched


@pytest.mark.parametrize("host", ["127.0.0.1", "127.0.0.1:8000", "localhost:8000", "LOCALHOST", "[::1]:8000", "[::1]"])
def test_loopback_host_headers_are_served(served: Served, host: str) -> None:
    for path in ("/healthz", "/metrics"):
        assert served.client.get(path, headers={"host": host}).status_code == 200


@pytest.mark.parametrize("host", ["evil.example", "evil.example:8000", "127.0.0.1.evil.example", "[::2]:8000", ""])
def test_other_host_headers_are_refused(served: Served, host: str) -> None:
    for path in ("/healthz", "/metrics"):
        assert served.client.get(path, headers={"host": host}).status_code == 403


def test_a_slow_metrics_read_is_cut_by_the_statement_timeout(served: Served, monkeypatch: pytest.MonkeyPatch) -> None:
    def slow(conn: Conn, state: object) -> list[object]:
        conn.execute("SELECT pg_sleep(30)")
        return []

    monkeypatch.setattr(health_probe, "STATEMENT_TIMEOUT_MS", 200)
    monkeypatch.setattr(metrics, "from_database", slow)
    served.routes.metrics_cache._at = None  # the fixture's earlier reads are not cached
    t0 = time.monotonic()
    r = served.client.get("/metrics")
    assert time.monotonic() - t0 < 10.0
    assert "ddra_database_up 0" in r.text


def _blocked(conn: Conn) -> None:
    run = runs.create(conn, repo="acme/widget", pr_number=7, head_sha="a" * 40, base_sha="b" * 40)
    assert run is not None
    runs.transition(conn, run.run_id, State.PREFLIGHT)
    runs.transition(conn, run.run_id, State.NEEDS_HUMAN, reason="install_script", data={"findings": ["install_script"]})
    conn.commit()


def test_a_gate_count_read_that_times_out_leaves_out_only_its_metric(
    served: Served, conn: Conn, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    served.routes.metrics_cache = SingleFlight(served.routes._metrics_text, 0.0)
    _blocked(conn)
    with monkeypatch.context() as m:
        m.setattr(health_probe, "STATEMENT_TIMEOUT_MS", 500)
        m.setattr(gate_events, "between", lambda c, *_args: c.execute("SELECT pg_sleep(30)").fetchall())
        text = served.client.get("/metrics").text
    assert "ddra_gate_findings_total" not in text
    assert "gate findings left out of /metrics: QueryCanceled" in caplog.text
    assert "ddra_runs_ended_total 1\n" in text
    assert "ddra_database_up 1\n" in text
    text = served.client.get("/metrics").text  # the next refresh covers what the failed one did not read
    assert 'ddra_gate_findings_total{code="install_script",outcome="blocked"} 1\n' in text


def test_a_connection_lost_in_the_gate_count_read_is_a_database_down(
    served: Served, monkeypatch: pytest.MonkeyPatch
) -> None:
    served.routes.metrics_cache = SingleFlight(served.routes._metrics_text, 0.0)
    lost = "SELECT pg_terminate_backend(pg_backend_pid())"
    monkeypatch.setattr(gate_events, "between", lambda c, *_args: c.execute(lost).fetchall())
    assert "ddra_database_up 0\n" in served.client.get("/metrics").text


def test_metrics_while_the_only_refresh_is_running_is_503_not_a_wait(
    served: Served, monkeypatch: pytest.MonkeyPatch
) -> None:
    ops = served.routes
    started, finish = threading.Event(), threading.Event()

    def slow() -> str:
        started.set()
        assert finish.wait(10.0)
        return "x 1\n"

    monkeypatch.setattr(ops.metrics_cache, "_compute", slow)
    ops.metrics_cache._value, ops.metrics_cache._at = None, None
    out: list[int] = []
    t = threading.Thread(target=lambda: out.append(served.client.get("/metrics").status_code))
    t.start()
    assert started.wait(10.0)
    assert served.client.get("/metrics").status_code == 503  # answered at once, no second connection
    finish.set()
    t.join(10.0)
    assert out == [200]


def test_the_webhook_route_is_not_held_to_the_loopback_host_check(served: Served) -> None:
    gh = FakeGitHub(webhook_secret=SECRET)
    pr = gh.seed_pr("acme/widget", number=7)
    d = gh.webhooks.pull_request(gh.repo("acme/widget"), pr, "opened")
    r = served.client.post("/webhooks/github", content=d.body, headers=d.headers | {"host": "evil.example"})
    assert r.status_code == 202  # GitHub (or Caddy) sends its own Host; the signature is the check there


def test_the_mac_override_shows_in_the_metrics(conn: Conn, tmp_path: Path) -> None:
    settings_file = tmp_path / "repos.toml"
    settings_file.write_text('version = 1\n[repos."acme/widget"]\n')
    settings_file.chmod(0o600)
    cfg = _settings(conn).model_copy(update={"repo_settings": settings_file, "repo_settings_self_owned": True})
    app = create_app(cfg, engine=StubEngine(), sweeper=lambda _c: None, lock_watch_s=0.05)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        assert "ddra_repo_settings_self_owned 1" in client.get("/metrics").text


def test_a_github_outage_shows_and_healthz_stays_200(served: Served, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = Calls(clock=lambda: 90_000.0)
    monkeypatch.setattr(ops_state, "GITHUB", calls)
    monkeypatch.setattr(metrics, "GITHUB", calls)
    calls.contact()
    calls._clock = lambda: 100_000.0
    calls.failed("auth")
    assert "github_contact_age_s" not in served.client.get("/healthz").json()  # no repo listed
    served.ops.watches_github = True
    ok, body = served.routes._health()
    assert ok
    assert body["github_contact_age_s"] == 10_000
    text = served.routes._metrics_text()
    assert 'ddra_github_errors_total{kind="auth"} 1' in text
    assert 'ddra_model_errors_total{kind="network"} ' in text
    assert "ddra_github_last_contact_age_seconds 10000" in text
    assert f'ddra_build_info{{version="{version.installed()}"}} 1' in text


def test_a_service_with_a_listed_repo_watches_github_without_asking_at_start(conn: Conn) -> None:
    def no_clients(_cfg: Settings) -> Clients:
        raise AssertionError("no request to GitHub at the start")

    cfg = _settings(conn).model_copy(update={"repos": "o/a"})
    app = create_app(cfg, engine=StubEngine(), sweeper=lambda _c: None, poll_clients=no_clients)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        assert client.get("/healthz").json()["github_contact_age_s"] < 60
