"""A paid call's intent is released as unpaid only for an error from the API request itself; any other failure keeps
it counted at its reservation (storage/call_intents.py)."""

from typing import Any

import anthropic
import pytest

from ddra.pricing import load_prices
from ddra.storage import call_intents, replay_check
from ddra.workflows import round_steps, runtime


def _step(monkeypatch: pytest.MonkeyPatch, error: Exception) -> list[str]:
    released: list[str] = []

    class Provider:
        def complete(self, **_: Any) -> Any:
            raise error

    runtime.configure(runtime.Runtime(Provider(), load_prices(), "postgresql://unused"))
    monkeypatch.setattr(replay_check, "begin_checked", lambda conn, **k: None)  # the caps have room
    monkeypatch.setattr(call_intents, "release", lambda conn, **k: released.append(k["call_key"]))
    monkeypatch.setattr(round_steps, "with_db", lambda url, block, **k: block(None))
    fn = getattr(round_steps.model_turn_step, "__wrapped__", round_steps.model_turn_step)
    with pytest.raises(Exception):  # noqa: B017, PT011 - each case raises its own type
        fn("r", 1, 1, [{"role": "user", "content": "x"}], 0.4)
    return released


def test_an_api_error_releases_the_intent(monkeypatch: pytest.MonkeyPatch) -> None:
    error = anthropic.BadRequestError.__new__(anthropic.BadRequestError)  # a 400: the API answered with an error
    Exception.__init__(error, "bad request")
    assert _step(monkeypatch, error) == ["r:1:1"]


def test_a_failure_after_the_answer_keeps_the_call_counted(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _step(monkeypatch, KeyError("content")) == []
