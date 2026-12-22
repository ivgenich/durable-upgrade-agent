"""Endings the repo or the setup causes have their own reason, not `internal_error:<type>`, and the same steps."""

import pickle
from typing import Any

import pytest

from ddra.approval.next_steps import NEXT_STEP
from ddra.github.checkout import CheckoutError
from ddra.github.errors import MovedError, RequestRejectedError, ResponseTooLargeError
from ddra.sandbox.docker_host import DockerUnavailableError
from ddra.sandbox.docker_runner import SandboxInfraError
from ddra.workflows import pr_steps as s
from ddra.workflows import pr_workflow as wf
from ddra.workflows.durable_retry import SandboxUnavailableError
from tests.unit.test_handover_wiring import _handovers, _run
from tests.unit.test_handover_wiring import calls as calls  # the stubbed run (fixture)

CASES = [
    (CheckoutError("too many files in archive"), "checkout_refused"),
    (ResponseTooLargeError("GET /repos/a/b/tarball/x: over 1 bytes"), "checkout_refused"),
    (MovedError("GET /repos/a/b: HTTP 301: GitHub moved a/b"), "repo_moved"),
    (RequestRejectedError("GET /repos/a/b: HTTP 404"), "github_refused"),
    (SandboxInfraError("docker run failed (rc 125): manifest unknown"), "sandbox_failed"),
]


@pytest.mark.parametrize(("exc", "code"), CASES)
def test_the_reason_survives_the_recorded_error(exc: Exception, code: str) -> None:
    """DBOS pickles a step's error: the one read back on replay gives the same reason."""
    for seen in (exc, pickle.loads(pickle.dumps(exc))):  # noqa: S301 - our own bytes
        assert wf._error_reason(seen) == (code, False)
    assert code in NEXT_STEP


def test_outages_and_bugs_keep_their_reasons() -> None:
    assert wf._error_reason(SandboxUnavailableError("down")) == ("docker_unavailable", True)
    assert wf._error_reason(KeyError("x")) == ("internal_error:KeyError", False)
    assert wf._error_reason(DockerUnavailableError("x"))[1] is False  # only the durable wait makes it an outage


@pytest.fixture
def ended(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(s, "fail_step", lambda run_id, reason, detail: {"state": "FAILED", "reason": reason})


def _raise(exc: Exception) -> Any:
    def step(*_a: Any, **_k: Any) -> Any:
        raise exc

    return step


def test_a_repo_that_cannot_be_unpacked_ends_with_its_own_reason(
    monkeypatch: pytest.MonkeyPatch, calls: list[tuple[Any, ...]], ended: None
) -> None:
    """Before both trees are there, no hand-over is posted, as for every such ending."""
    monkeypatch.setattr(s, "checkout_step", _raise(CheckoutError("paths differ only in case")))
    assert _run() == {"state": "FAILED", "reason": "checkout_refused"}
    assert _handovers(calls) == []


def test_a_sandbox_that_cannot_start_is_handed_over_with_its_reason(
    monkeypatch: pytest.MonkeyPatch, calls: list[tuple[Any, ...]], ended: None
) -> None:
    monkeypatch.setattr(s, "verify_check_step", _raise(SandboxInfraError("docker run failed (rc 125)")))
    assert _run() == {"state": "FAILED", "reason": "sandbox_failed"}
    [post] = _handovers(calls)  # the same hand-over step an internal_error had
    assert post[4:6] == ("FAILED", "sandbox_failed")
