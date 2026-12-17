"""Every exception from a shadow attempt ends in a ledger row with its spend; the night stops only after a failure the
next case would repeat. Through the real bench path with Docker faked (fixtures from test_repair_spend)."""

from collections.abc import Callable
from pathlib import Path
from typing import Any

import anthropic
import httpx2 as httpx
import pytest

from ddra.agent.mock_provider import MockProvider, tool_turn
from ddra.agent.pricing import UnpricedModelError
from ddra.agent.provider import Provider, Turn
from ddra.bench.run import InstallFailedError
from ddra.shadow import failure, ledger, repair
from ddra.shadow.caps import Caps
from ddra.shadow.spend import SpendMeter
from tests.unit.shadow.test_repair import case
from tests.unit.shadow.test_repair_spend import NOW, PAID, Sandbox, _attempt, sandbox  # noqa: F401

REQUEST = httpx.Request("POST", "https://api.anthropic.com/v1/messages")


def _status(cls: type[anthropic.APIStatusError], code: int) -> anthropic.APIStatusError:
    return cls("refused", response=httpx.Response(code, request=REQUEST), body=None)


class Raises:
    """One priced read, then a call that raises `exc`."""

    def __init__(self, exc: Exception) -> None:
        self.inner = MockProvider([tool_turn(("read_file", {"path": "index.js"}))])
        self.exc = exc

    def complete(self, *, system: str, tools: list[dict[str, Any]], messages: list[dict[str, Any]]) -> Turn:
        if not self.inner.calls:
            return self.inner.complete(system=system, tools=tools, messages=messages)
        raise self.exc


def _night(tmp_path: Path, make: Callable[[], Provider]) -> tuple[list[ledger.RepairRecord], list[str]]:
    path = tmp_path / "ledger.jsonl"
    ledger.append(path, [case(n) for n in range(1, 4)])
    meter, logs = SpendMeter(), list[str]()
    done = repair.repair_all(path, lambda r: _attempt(make(), meter)(r), patches=tmp_path / "p", model=PAID,
                             caps=Caps(3.0, 0.5), now=lambda: NOW, log=logs.append, meter=meter)  # fmt: skip
    assert ledger.repairs(ledger.read(path)).keys() == {r.case_id for r in done}  # every attempt has its row
    return done, logs


@pytest.mark.usefixtures("sandbox")
def test_an_api_error_mid_call_books_the_cap_and_the_night_goes_on(tmp_path: Path) -> None:
    done, _logs = _night(tmp_path, lambda: Raises(anthropic.APIConnectionError(request=REQUEST)))
    assert len(done) == 3
    assert all(r.end_state.startswith("ERROR: APIConnectionError") and r.cost_usd == 0.5 for r in done)


@pytest.mark.parametrize(
    "exc",
    [
        _status(anthropic.AuthenticationError, 401),
        _status(anthropic.PermissionDeniedError, 403),
        UnpricedModelError("no price for claude-x"),
        KeyError("a bug"),
    ],
    ids=["auth", "permission", "unpriced", "unexpected"],
)
@pytest.mark.usefixtures("sandbox")
def test_a_failure_the_next_case_would_repeat_writes_its_row_and_stops_the_night(tmp_path: Path,
                                                                                 exc: Exception) -> None:  # fmt: skip
    done, logs = _night(tmp_path, lambda: Raises(exc))
    assert len(done) == 1
    assert done[0].end_state.startswith(f"ERROR: {type(exc).__name__}")
    # A status refusal (401, 403, 404, 402) is not billed: the earlier priced call's $0.05 only. Others: unknown.
    refused = isinstance(exc, anthropic.APIStatusError)
    assert done[0].cost_usd == (0.05 if refused else 0.5)
    assert any("would fail the same way; 2 left unrepaired" in line for line in logs)


def test_install_state_keeps_the_end_without_terminal_codes() -> None:
    tail = "npm error code E403\n\x1b[31mnpm error 403 Forbidden - GET https://cdn.example/x.tgz\x1b[0m\x07"
    exc = RuntimeError("o__r__1__abc: install failed: " + "npm warn deprecated thing\n" * 40 + tail)
    state = failure.install_state(ledger.NOT_INSTALLED, exc)
    assert len(state) <= failure.MAX_STATE
    assert state.startswith("NOT_REPAIRABLE: install failed: ")
    assert state.endswith("npm error 403 Forbidden - GET https://cdn.example/x.tgz")
    assert "\x1b" not in state
    assert "\x07" not in state
    assert "\n" not in state


def test_error_state_is_bounded_and_clean() -> None:
    state = failure.error_state(ValueError("bad\x00value\n" * 100))
    assert len(state) == failure.MAX_STATE
    assert "\x00" not in state


def test_install_state_drops_npm_usage_text_and_keeps_the_reason() -> None:
    usage = "".join(f"npm error [--option-{n}]\n" for n in range(30))
    output = (
        "npm error code EUSAGE\nnpm error\nnpm error `npm ci` can only install packages when your package.json and"
        " package-lock.json are in sync.\nnpm error\nnpm error Missing: @noble/hashes@2.5.0 from lock file\n"
        "npm error\nnpm error Clean install a project\nnpm error\nnpm error Usage:\nnpm error npm ci\n"
        f"npm error\nnpm error Options:\n{usage}npm error\nnpm error aliases: clean-install, ic\n"
        'npm error Run "npm help ci" for more info\nnpm notice New major version of npm available!\n'
    )
    exc = InstallFailedError("c: install failed: " + output[-500:], output)
    state = failure.install_state(ledger.NOT_INSTALLED, exc)
    assert state.endswith("npm error Missing: @noble/hashes@2.5.0 from lock file")
    assert "--option" not in state
    assert len(state) <= failure.MAX_STATE
