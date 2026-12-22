"""A failpoint does no work after its kill. macOS can let the calling thread run on for a moment after SIGKILL."""

import os
import signal
import time

import pytest

from ddra.core import failpoints


class _StillHereError(Exception):
    pass


def test_nothing_runs_after_the_kill(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[tuple[int, int]] = []

    def late_kill(pid: int, sig: int) -> None:  # a kill that has not taken effect yet
        sent.append((pid, sig))

    def held(_: float) -> None:
        raise _StillHereError

    monkeypatch.setenv(failpoints.ENV, "here")
    monkeypatch.setattr(os, "kill", late_kill)
    monkeypatch.setattr(time, "sleep", held)
    failpoints.failpoint("elsewhere")
    assert sent == []
    with pytest.raises(_StillHereError):
        failpoints.failpoint("here")
    assert sent == [(os.getpid(), signal.SIGKILL)]
