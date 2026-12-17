"""The container healthcheck passes on the service's own checks, not on the sandbox engine."""

from ddra.app import liveness

OK = {"database": "ok", "instance_lock": "ok", "drain_loop": "ok", "poll_loop": "off"}


def test_a_down_sandbox_engine_does_not_fail_liveness() -> None:
    assert liveness.live({"status": "failing", "checks": {**OK, "sandbox_runtime": "runtime runsc not available"}})


def test_a_failing_service_check_fails_liveness() -> None:
    assert not liveness.live({"checks": {**OK, "database": "no answer"}})
    assert not liveness.live({"checks": {**OK, "drain_loop": "last pass 412 s ago (limit 300 s)"}})


def test_no_body_or_a_missing_check_is_not_live() -> None:
    assert not liveness.live(None)
    assert not liveness.live({"status": "busy"})
    assert not liveness.live({"checks": {"database": "ok"}})
