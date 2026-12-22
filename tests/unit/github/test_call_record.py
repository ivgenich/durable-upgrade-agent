"""What counts as contact with GitHub, and the kind of each failure (github/call_record.py), through the real client."""

from collections.abc import Callable
from typing import Any

import httpx
import pytest

from ddra.core.outside_calls import KINDS, Calls
from ddra.github import call_record
from ddra.github.client import GitHubClient
from ddra.github.conditional import ConditionalCache
from ddra.github.errors import GitHubError

Handler = Callable[[httpx.Request], httpx.Response]


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> Calls:
    fresh = Calls(clock=lambda: 100.0)
    monkeypatch.setattr(call_record, "GITHUB", fresh)
    return fresh


def _client(handler: Handler) -> GitHubClient:
    return GitHubClient(httpx.Client(transport=httpx.MockTransport(handler)))


def _answer(status: int, **kwargs: Any) -> Handler:
    return lambda _r: httpx.Response(status, **kwargs)


def _drop(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("no route", request=request)


CASES: dict[str, tuple[Handler, str]] = {
    "revoked key": (_answer(401, json={"message": "Bad credentials"}), "auth"),
    "no permission": (_answer(403, json={"message": "Resource not accessible by integration"}), "auth"),
    "secondary limit": (_answer(403, json={"message": "You have exceeded a secondary rate limit"}), "rate_limit"),
    "primary limit": (_answer(403, headers={"x-ratelimit-remaining": "0"}), "rate_limit"),
    "429": (_answer(429), "rate_limit"),
    "502": (_answer(502), "server"),
    "404": (_answer(404), "other"),
    "moved": (_answer(301), "other"),
    "no route": (_drop, "network"),
}


@pytest.mark.parametrize("name", sorted(CASES))
@pytest.mark.parametrize(
    "ask",
    [
        lambda gh: gh.get("/repos/o/r"),
        lambda gh: gh.get_bytes("/repos/o/r/tarball/x"),
        lambda gh: ConditionalCache().get(gh, "/repos/o/r"),
    ],
    ids=["json", "download", "poll"],
)
def test_a_failure_counts_once_by_its_kind(calls: Calls, name: str, ask: Callable[[GitHubClient], object]) -> None:
    handler, kind = CASES[name]
    if name == "secondary limit" and "get_bytes" in ask.__code__.co_names:
        kind = "auth"  # a refused download's body is not read, so its reason is not known
    with pytest.raises(GitHubError):
        ask(_client(handler))
    assert calls.failures() == dict.fromkeys(KINDS, 0) | {kind: 1}
    assert calls.age_s() is None  # no contact


def test_an_answer_that_is_not_json_is_no_contact(calls: Calls) -> None:
    with pytest.raises(GitHubError):
        _client(_answer(200, text="<html>proxy</html>")).get("/repos/o/r")
    assert calls.failures()["other"] == 1
    assert calls.age_s() is None


def test_a_graphql_rate_limit_counts(calls: Calls) -> None:
    with pytest.raises(GitHubError):
        _client(_answer(200, json={"errors": [{"type": "RATE_LIMITED"}]})).graphql("q", {})
    assert calls.failures()["rate_limit"] == 1


def test_a_good_answer_and_a_304_are_contact(calls: Calls, monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "if-none-match" in request.headers:
            return httpx.Response(304)
        return httpx.Response(200, json={"id": 1}, headers={"etag": "e"})

    gh, cache = _client(handler), ConditionalCache()
    cache.get(gh, "/repos/o/r")
    assert calls.age_s() == 0.0
    again = Calls()
    monkeypatch.setattr(call_record, "GITHUB", again)
    cache.get(gh, "/repos/o/r")
    assert cache.not_modified == 1
    assert again.age_s() is not None


@pytest.mark.parametrize(
    ("path", "contact"),
    [("/repos/o/r/installation", False), ("/app/installations/1/access_tokens", False), ("/repos/o/app", True)],
)
def test_the_apps_own_requests_are_no_contact(calls: Calls, path: str, contact: bool) -> None:
    """GitHub answers the lookup also for a suspended App."""
    _client(_answer(200, json={"id": 1})).get(path)
    assert (calls.age_s() is not None) is contact
