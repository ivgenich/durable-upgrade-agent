"""A renamed or transferred repo: GitHub answers the old name with 301 (307 for a write), and the client does not
follow it. Every read path must raise MovedError naming the repo, never hand back GitHub's "Moved Permanently" note
as the answer (the poller once took its keys for a list of PRs and failed the whole pass)."""

from collections.abc import Callable

import httpx
import pytest

from ddra.github.client import GitHubClient
from ddra.github.conditional import ConditionalCache
from ddra.github.errors import MovedError, RequestRejectedError

API = "https://api.github.com"
NOTE = {"message": "Moved Permanently", "url": f"{API}/repositories/1"}


def _gh(status: int, seen: list[str] | None = None) -> GitHubClient:
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request.url.path)
        return httpx.Response(status, json=NOTE, headers={"Location": NOTE["url"], "etag": '"e1"'})

    return GitHubClient(httpx.Client(transport=httpx.MockTransport(handler)), API)


READS: dict[str, Callable[[GitHubClient], object]] = {
    "get": lambda gh: gh.get("/repos/old/name"),
    "get_with_headers": lambda gh: gh.get_with_headers("/repos/old/name/installation", {}),
    "cache.get": lambda gh: ConditionalCache().get(gh, "/repos/old/name"),
    "cache.get_all": lambda gh: ConditionalCache().get_all(gh, "/repos/old/name/pulls", state="open"),
    "cache.get_all key": lambda gh: ConditionalCache().get_all(gh, "/repos/old/name/x", key="check_suites"),
}


@pytest.mark.parametrize("status", [301, 307, 308])
@pytest.mark.parametrize("read", READS)
def test_a_redirect_is_an_error_that_names_the_repo(read: str, status: int) -> None:
    with pytest.raises(MovedError) as info:
        READS[read](_gh(status))
    said = str(info.value)
    assert "GitHub moved old/name (renamed or transferred?)" in said
    assert "update DDRA_REPOS / repos.toml" in said


@pytest.mark.parametrize("write", ["post", "patch"])
def test_a_write_is_not_sent_on_to_the_new_address(write: str) -> None:
    seen: list[str] = []
    gh = _gh(307, seen)
    with pytest.raises(MovedError):
        getattr(gh, write)("/repos/old/name/issues/1/comments", {"body": "x"})
    assert seen == ["/repos/old/name/issues/1/comments"]  # one request, never followed


def test_a_moved_error_is_a_definite_refusal() -> None:
    assert issubclass(MovedError, RequestRejectedError)  # nothing was read or written: callers treat it like a 4xx


@pytest.mark.parametrize(("status", "path"), [(302, "/repos/o/r"), (303, "/repos/o/r"), (307, "/user/1"), (300, "/x")])
def test_another_redirect_is_refused_and_not_called_a_move(status: int, path: str) -> None:
    with pytest.raises(RequestRejectedError) as info:
        _gh(status).get(path)
    assert not isinstance(info.value, MovedError)
    assert str(info.value) == f"GET {path}: GitHub redirected {path} (HTTP {status}); not followed"
