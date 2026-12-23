"""GitHubClient error mapping: rate limits, unclear answers, capped downloads, GraphQL RATE_LIMITED."""

import pickle
import time
from collections.abc import Callable

import httpx
import pytest

from ddra.github import client as client_mod
from ddra.github.client import GitHubClient
from ddra.github.errors import RateLimitedError, RequestRejectedError, ResponseTooLargeError, UnclearResponseError

API = "https://api.github.com"


def _gh(handler: Callable[[httpx.Request], httpx.Response]) -> GitHubClient:
    return GitHubClient(httpx.Client(transport=httpx.MockTransport(handler), base_url=API))


def _answer(status: int, headers: dict[str, str] | None = None, content: bytes = b"{}") -> GitHubClient:
    return _gh(lambda _req: httpx.Response(status, headers=headers or {}, content=content))


def test_primary_rate_limit_waits_until_the_reset() -> None:
    reset = str(int(time.time()) + 120)
    gh = _answer(403, {"x-ratelimit-remaining": "0", "x-ratelimit-reset": reset})
    with pytest.raises(RateLimitedError) as info:
        gh.get("/repos/o/r")
    assert 100 < info.value.retry_after_s <= 120


def test_rate_limit_wait_is_capped() -> None:
    reset = str(int(time.time()) + 10 * 3600)
    with pytest.raises(RateLimitedError) as info:
        _answer(429, {"x-ratelimit-remaining": "0", "x-ratelimit-reset": reset}).get("/x")
    assert info.value.retry_after_s == client_mod.MAX_RATE_LIMIT_WAIT_S


def test_a_403_without_rate_limit_signs_is_a_refusal() -> None:
    with pytest.raises(RequestRejectedError):
        _answer(403, {"x-ratelimit-remaining": "4999"}).get("/x")


def test_rate_limited_error_survives_pickling_with_one_message() -> None:
    again = pickle.loads(pickle.dumps(RateLimitedError(30.0)))  # noqa: S301 - DBOS records step errors this way
    assert again.retry_after_s == 30.0
    assert str(again) == "rate limited, retry after 30.0s"


@pytest.mark.parametrize("status", [500, 502, 503])
def test_get_bytes_maps_server_errors_to_unclear(status: int) -> None:
    with pytest.raises(UnclearResponseError):
        _answer(status).get_bytes("/repos/o/r/tarball/abc")


def test_get_bytes_maps_429_to_rate_limited() -> None:
    with pytest.raises(RateLimitedError):
        _answer(429, {"retry-after": "7"}).get_bytes("/repos/o/r/tarball/abc")


def test_get_bytes_maps_timeouts_to_unclear() -> None:
    def hang(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    with pytest.raises(UnclearResponseError):
        _gh(hang).get_bytes("/repos/o/r/tarball/abc")


def test_get_bytes_returns_the_body_under_the_cap() -> None:
    assert _answer(200, content=b"x" * 10).get_bytes("/t", max_bytes=10) == b"x" * 10


def test_get_bytes_stops_over_the_cap() -> None:
    def chunks(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=iter([b"x" * 8, b"x" * 8]))  # streamed, no content-length

    with pytest.raises(ResponseTooLargeError):
        _gh(chunks).get_bytes("/t", max_bytes=10)


def test_get_bytes_refuses_a_declared_size_over_the_cap() -> None:
    with pytest.raises(ResponseTooLargeError):
        _answer(200, {"content-length": "11"}, b"x" * 11).get_bytes("/t", max_bytes=10)


def test_graphql_rate_limited_is_transient_not_an_error_outcome() -> None:
    body = b'{"errors": [{"type": "RATE_LIMITED", "message": "API rate limit exceeded"}]}'
    with pytest.raises(RateLimitedError):
        _answer(200, {"content-type": "application/json"}, body).graphql("query { x }", {})


def test_graphql_other_errors_are_returned_to_the_caller() -> None:
    body = b'{"errors": [{"type": "STALE_DATA", "message": "Expected head"}]}'
    result = _answer(200, {"content-type": "application/json"}, body).graphql("query { x }", {})
    assert result["errors"][0]["type"] == "STALE_DATA"


def test_a_400_in_html_is_unclear_and_one_in_json_is_a_refusal() -> None:
    """Seen live: GitHub refused a comment with its HTML "Bad request" page and took the same one minutes later."""
    page = _answer(400, {"content-type": "text/html; charset=utf-8"}, b"<html><title>Bad request</title></html>")
    with pytest.raises(UnclearResponseError, match="HTTP 400"):
        page.post("/repos/o/r/issues/1/comments", {"body": "x"})
    with pytest.raises(RequestRejectedError, match="HTTP 400"):
        _answer(400, {"content-type": "application/json"}).post("/repos/o/r/issues/1/comments", {"body": "x"})


@pytest.mark.parametrize("body", [b"<html>502 Bad Gateway</html>", b"", b"{not json"])
def test_a_2xx_that_is_not_json_is_unclear(body: bytes) -> None:
    # V1-02: a proxy's HTML page with HTTP 200 must not crash the caller as a JSONDecodeError.
    with pytest.raises(UnclearResponseError, match="not JSON"):
        _answer(200, content=body).get("/repos/o/r/collaborators/alice/permission")


@pytest.mark.parametrize("body", [b"[]", b"null", b'"write"'])
def test_a_graphql_answer_that_is_not_an_object_is_unclear(body: bytes) -> None:
    with pytest.raises(UnclearResponseError, match="not a JSON object"):
        _answer(200, content=body).graphql("query { x }", {})


@pytest.mark.parametrize("body", [b"[]", b"null", b'"write"', b"42"])
def test_can_write_is_false_for_an_answer_that_is_not_an_object(body: bytes) -> None:
    from ddra.github.permissions import can_write

    assert can_write(_answer(200, content=body), "o/r", "alice") is False
