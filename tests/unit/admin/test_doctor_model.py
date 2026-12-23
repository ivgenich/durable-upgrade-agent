"""Doctor's model line (price file only) and --check-key: the real SDK client on a scripted transport, no network."""

import io
import json
from collections.abc import Callable
from typing import Any

import anthropic
import httpx2
import pytest
from pydantic import SecretStr

from ddra.admin.doctor import checks_model, run
from ddra.admin.doctor.key_check import CHECK, TIMEOUT_S, check_key
from ddra.admin.doctor.result import Line, fail
from ddra.core.repo_settings import RepoPolicy
from tests.unit.admin.doctor_fakes import FakeGitHub, facts, settings

KEY = "sk-ant-not-a-real-key-0123456789"
SECRET_TEXT = "API message text that must not be shown"
CFG = settings(anthropic_api_key=SecretStr(KEY))
Answer = Callable[[httpx2.Request], httpx2.Response]


def _ask(answer: Answer) -> tuple[Line, list[httpx2.Request]]:
    seen: list[httpx2.Request] = []

    def handle(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return answer(request)

    http = httpx2.Client(transport=httpx2.MockTransport(handle))
    client = anthropic.Anthropic(api_key=KEY, base_url="https://api.anthropic.com", max_retries=0, http_client=http)
    return check_key(CFG, client=client), seen


def _error(status: int, kind: str) -> Answer:
    body = {"type": "error", "error": {"type": kind, "message": f"{SECRET_TEXT} {KEY}"}}
    return lambda _r: httpx2.Response(status, json=body)


def test_a_priced_model_is_ok_and_shows_the_fallback() -> None:
    line = checks_model.model(facts())
    assert (line.status, "has a price" in line.why, "fallback on" in line.why) == ("OK", True, True)
    assert "fallback off" in checks_model.model(facts(cfg=settings(model_fallback=False))).why


def test_an_unpriced_model_fails_with_the_priced_ones() -> None:
    line = checks_model.model(facts(cfg=settings(model="claude-x")))
    assert line.status == "FAIL"
    assert "claude-x" in line.why
    assert "claude-sonnet-5-5" in line.why
    assert "DDRA_MODEL" in line.fix


def test_an_accepted_key_is_ok_after_one_free_count() -> None:
    line, seen = _ask(lambda _r: httpx2.Response(200, json={"input_tokens": 8}))
    assert line.status == "OK"
    assert [(r.method, r.url.path) for r in seen] == [("POST", "/v1/messages/count_tokens")]
    body = json.loads(seen[0].content)
    assert body == {"model": CFG.model, "messages": [{"role": "user", "content": "ping"}]}
    assert "anthropic-beta" not in seen[0].headers
    assert set(seen[0].extensions["timeout"].values()) == {TIMEOUT_S}


@pytest.mark.parametrize(
    ("status", "kind", "fix"),
    [
        (400, "invalid_request_error", "DDRA_MODEL"),
        (401, "authentication_error", "ANTHROPIC_API_KEY"),
        (402, "billing_error", "billing"),
        (403, "permission_error", "workspace"),
        (404, "not_found_error", "DDRA_MODEL"),
    ],
)
def test_a_refusal_fails_with_a_next_step(status: int, kind: str, fix: str) -> None:
    line, seen = _ask(_error(status, kind))
    assert line.status == "FAIL"
    assert f"HTTP {status}" in line.why
    assert fix in line.fix
    _nothing_leaks(line)
    assert len(seen) == 1


@pytest.mark.parametrize(
    ("status", "kind"), [(429, "rate_limit_error"), (500, "api_error"), (529, "overloaded_error"), (409, "conflict")]
)
def test_an_api_that_cannot_answer_warns_after_one_try(status: int, kind: str) -> None:
    line, seen = _ask(_error(status, kind))
    assert line.status == "WARN"
    _nothing_leaks(line)
    assert len(seen) == 1


def test_a_proxy_that_answers_is_not_a_refused_key() -> None:
    line, _ = _ask(lambda _r: httpx2.Response(403, text=f"<html>{SECRET_TEXT}</html>"))
    assert line.status == "WARN"
    assert "before the Anthropic API" in line.why
    _nothing_leaks(line)


@pytest.mark.parametrize("error", [httpx2.ConnectError(SECRET_TEXT), httpx2.ReadTimeout(SECRET_TEXT)])
def test_unreachable_warns_after_one_try(error: Exception) -> None:
    def down(_r: httpx2.Request) -> httpx2.Response:
        raise error

    line, seen = _ask(down)
    assert line.status == "WARN"
    assert "no usable answer" in line.why
    _nothing_leaks(line)
    assert len(seen) == 1


@pytest.mark.parametrize("key", [None, "sk-ant-a\nb", "sk-ant a", "sk-ant-\u00e9"])
def test_a_missing_or_broken_key_fails_without_a_request(key: str | None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("ddra.admin.doctor.key_check.make_client", lambda **_k: pytest.fail("asked"))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    line = check_key(settings(anthropic_api_key=None if key is None else SecretStr(key)))
    assert line.status == "FAIL"
    assert key is None or key not in line.why + line.fix


def test_the_client_makes_no_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: dict[str, Any] = {}

    def client(**kw: Any) -> Any:
        asked.update(kw)
        raise RuntimeError(KEY)

    monkeypatch.setattr("ddra.admin.doctor.key_check.make_client", client)
    line = check_key(CFG)
    assert asked == {"api_key": KEY, "sdk_retries": 0}
    assert line.status == "WARN"
    _nothing_leaks(line)


@pytest.mark.parametrize("asked", [False, True])
def test_doctor_asks_only_with_the_flag_and_a_refusal_exits_1(asked: bool) -> None:
    calls: list[str] = []

    def key(_s: object) -> Line:
        calls.append("asked")
        return fail(CHECK, "refused", "fix it")

    out = io.StringIO()
    code = run.main(
        "acme/widget",
        as_json_output=False,
        settings=CFG,
        out=out,
        ask_anthropic=asked,
        reader=lambda _s: FakeGitHub(),
        policy=lambda s: (RepoPolicy.from_repo_list(s.repo_list, s.push_policy), ""),
        db=lambda _url: (None, "connection refused"),
        key=key,
    )
    assert (code, calls) == ((1, ["asked"]) if asked else (0, []))
    assert (CHECK in out.getvalue()) is asked


def _nothing_leaks(line: Line) -> None:
    assert KEY not in line.why + line.fix
    assert SECRET_TEXT not in line.why + line.fix
