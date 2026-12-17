"""/healthz rules (app/health.py) and the cached sandbox runtime check (app/health_probe.py), with no I/O."""

import pytest

from ddra.app import health
from ddra.app.health_probe import SandboxCache
from ddra.sandbox.runtime_check import SandboxRuntimeError


def _inputs(**changes: object) -> health.Inputs:
    base: dict[str, object] = {
        "database_ok": True,
        "lock_held": True,
        "drain_age_s": 1.0,
        "drain_interval_s": 5.0,
        "poll_age_s": None,
        "poll_interval_s": None,
        "sandbox": "off",
    }
    return health.Inputs(**(base | changes))  # type: ignore[arg-type]


def test_all_checks_passing_is_healthy_and_names_no_failure() -> None:
    found = health.checks(_inputs())
    assert health.healthy(found)
    assert health.body(found) == {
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


@pytest.mark.parametrize(
    ("changes", "failing"),
    [
        ({"database_ok": False, "lock_held": None}, ["database", "instance_lock"]),
        ({"lock_held": False}, ["instance_lock"]),
        ({"drain_age_s": None}, ["drain_loop"]),
        ({"drain_age_s": 301.0}, ["drain_loop"]),
        ({"poll_interval_s": 180.0, "poll_age_s": None}, ["poll_loop"]),
        ({"poll_interval_s": 180.0, "poll_age_s": 661.0}, ["poll_loop"]),
        ({"sandbox": "runtime runsc not available"}, ["sandbox_runtime"]),
    ],
)
def test_each_failing_check_is_named(changes: dict[str, object], failing: list[str]) -> None:
    found = health.checks(_inputs(**changes))
    assert not health.healthy(found)
    assert health.body(found)["failing"] == failing


def test_drain_limit_is_five_minutes_or_three_intervals() -> None:
    assert health.drain_stale_after(5.0) == 300.0
    assert health.drain_stale_after(200.0) == 600.0
    assert health.checks(_inputs(drain_age_s=300.0))["drain_loop"] == "ok"


def test_poll_limit_is_two_intervals_plus_grace() -> None:
    assert health.poll_stale_after(180.0) == 660.0
    assert health.checks(_inputs(poll_interval_s=180.0, poll_age_s=660.0))["poll_loop"] == "ok"


def test_a_failing_reason_carries_no_exception_text() -> None:
    found = health.checks(_inputs(database_ok=False, lock_held=None, drain_age_s=999.0))
    assert found["database"] == "no answer"
    assert found["drain_loop"] == "last pass 999 s ago (limit 300 s)"


def test_sandbox_not_required_makes_no_docker_call() -> None:
    calls: list[str] = []
    cache = SandboxCache(check=lambda configured, required: calls.append(configured), spawn=lambda work: work())
    assert cache.result("runc", None, now=0.0) == "off"
    assert calls == []


def test_sandbox_result_is_kept_for_the_ttl_then_asked_again() -> None:
    answers = [None, SandboxRuntimeError("Docker has no runtime named runsc")]
    calls: list[str] = []

    def check(configured: str, required: str | None) -> None:
        calls.append(configured)
        answer = answers[len(calls) - 1]
        if answer is not None:
            raise answer

    cache = SandboxCache(check=check, ttl_s=60.0, spawn=lambda work: work())
    assert cache.result("runsc", "runsc", now=0.0) == "ok"
    assert cache.result("runsc", "runsc", now=59.0) == "ok"
    assert len(calls) == 1
    assert cache.result("runsc", "runsc", now=60.0) == "runtime runsc not available"
    assert len(calls) == 2


def test_a_stale_sandbox_answer_is_refreshed_off_the_request_path() -> None:
    pending: list[object] = []
    cache = SandboxCache(check=lambda configured, required: None, ttl_s=60.0, spawn=pending.append)
    assert cache.result("runsc", "runsc", now=0.0) == "not checked yet"  # the probe has not run: no wait
    assert cache.result("runsc", "runsc", now=1.0) == "not checked yet"
    assert len(pending) == 1  # one probe at a time
    pending.pop()()  # type: ignore[operator]
    assert cache.result("runsc", "runsc", now=2.0) == "ok"


def test_a_spawn_that_fails_keeps_the_last_answer_and_tries_again() -> None:
    calls: list[int] = []

    def spawn(_work: object) -> None:
        calls.append(1)
        raise RuntimeError("can't start new thread")

    cache = SandboxCache(check=lambda configured, required: None, spawn=spawn)
    cache.seed("ok", now=-100.0)  # stale: the next call starts a probe
    assert cache.result("runsc", "runsc", now=0.0) == "ok"
    assert cache.result("runsc", "runsc", now=0.0) == "ok"
    assert len(calls) == 2


def test_the_start_answer_is_seeded_and_engine_down_follows_it() -> None:
    pending: list[object] = []
    cache = SandboxCache(check=lambda configured, required: None, spawn=pending.append)
    cache.seed("sandbox engine not reachable", now=0.0)
    assert cache.engine_down("runsc", "runsc", now=1.0)
    assert pending == []  # no second docker info right after the start check
    cache.seed("ok", now=2.0)
    assert not cache.engine_down("runsc", "runsc", now=3.0)
    assert not cache.engine_down("runc", None, now=3.0)  # nothing required: never held


@pytest.mark.parametrize(
    ("answer", "down"),
    [
        ("sandbox engine not reachable", True),
        ("sandbox engine TLS handshake failed", True),
        ("TLS files not readable", True),  # e.g. key.pem made unreadable while the service runs
        ("no access to the Docker socket", True),
        ("ok", False),
        ("not checked yet", False),
    ],
)
def test_engine_down_holds_on_every_failure(answer: str, down: bool) -> None:
    cache = SandboxCache(check=lambda configured, required: None, spawn=lambda work: None)
    cache.seed(answer, now=0.0)
    assert cache.engine_down("runsc", "runsc", now=1.0) is down
