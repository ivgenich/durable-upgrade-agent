"""A sandbox engine that does not answer at start does not stop ddra-serve (no crash loop): it starts, and /healthz
shows `sandbox_runtime` failing, and the drain loop holds new runs. A misconfigured runtime still stops it."""

import time

import pytest
from fastapi.testclient import TestClient

from ddra.app.main import create_app
from ddra.sandbox.runtime_check import SandboxRuntimeError
from ddra.storage.db import Conn
from tests.app.test_ops_endpoints import _settings
from tests.app.test_service import StubEngine

pytestmark = pytest.mark.integration


def test_an_unreachable_engine_at_start_is_waited_for_not_fatal(
    conn: Conn, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("DOCKER_HOST", "unix:///nonexistent/ddra-test/docker.sock")  # docker info fails at once
    cfg = _settings(conn).model_copy(update={"sandbox_runtime": "runsc", "require_sandbox_runtime": "runsc"})
    app = create_app(cfg, engine=StubEngine(), sweeper=lambda _c: None)
    assert "Starting anyway" in caplog.text
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        deadline = time.monotonic() + 30
        body: dict[str, object] = {}
        while time.monotonic() < deadline:
            response = client.get("/healthz")
            body = response.json()
            checks = body["checks"]
            assert isinstance(checks, dict)
            if checks["sandbox_runtime"] != "not checked yet":
                break
            time.sleep(0.2)
        assert response.status_code == 503
        assert body["failing"] == ["sandbox_runtime"]
        checks = body["checks"]
        assert isinstance(checks, dict)
        assert (checks["database"], checks["sandbox_runtime"]) == ("ok", "sandbox engine not reachable")
        assert app.state.drainer._held()  # no new run starts while the engine is down


def test_a_runtime_mismatch_still_stops_the_start(conn: Conn) -> None:
    cfg = _settings(conn).model_copy(update={"sandbox_runtime": "runc", "require_sandbox_runtime": "runsc"})
    with pytest.raises(SandboxRuntimeError, match="set DDRA_SANDBOX_RUNTIME=runsc"):
        create_app(cfg, engine=StubEngine(), sweeper=lambda _c: None)


def test_the_runs_see_the_same_engine_check_as_the_drainer(conn: Conn, monkeypatch: pytest.MonkeyPatch) -> None:
    """The runtime the workflows use carries the drainer's check, so a run superseded while the engine is down starts
    no successor (workflows/run_steps.successor_step)."""
    from collections.abc import Callable
    from typing import Any

    from ddra.agent.mock_provider import MockProvider
    from ddra.agent.pricing import PriceTable
    from ddra.app import main
    from ddra.workflows.runtime import Runtime
    from tests.helpers import PRICE_FILE

    monkeypatch.setenv("DOCKER_HOST", "unix:///nonexistent/ddra-test/docker.sock")
    cfg = _settings(conn).model_copy(update={"sandbox_runtime": "runsc", "require_sandbox_runtime": "runsc"})
    factories: list[Callable[[Any], Runtime]] = []

    def engine(_cfg: object, factory: Callable[[Any], Runtime]) -> StubEngine:
        factories.append(factory)
        return StubEngine()

    monkeypatch.setattr(main, "DBOSEngine", engine)
    monkeypatch.setattr(main, "require_service", lambda _cfg: None)
    plain = Runtime(MockProvider([]), PriceTable.load(PRICE_FILE), "postgresql://unused/x")
    app = create_app(cfg, runtime_factory=lambda _c, _p: plain, sweeper=lambda _c: None)
    rt = factories[0](cfg)
    assert not plain.engine_down()
    with TestClient(app, base_url="http://127.0.0.1:8000"):
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and not app.state.drainer._held():
            time.sleep(0.2)
        assert app.state.drainer._held()
        assert rt.engine_down()
