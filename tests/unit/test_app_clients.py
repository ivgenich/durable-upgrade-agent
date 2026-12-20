"""Each request carries the current installation token; one client per repo is reused."""

from pathlib import Path

import httpx
import pytest

from ddra.github import app_clients
from ddra.github.app_auth import InstallationTokens
from ddra.github.errors import RequestRejectedError


def test_token_attached_per_request_and_client_reused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pem = tmp_path / "app.pem"  # never read: token_for is replaced
    issued = iter(["tok-1", "tok-2"])
    monkeypatch.setattr(InstallationTokens, "token_for", lambda _self, _repo: next(issued))
    seen: list[str] = []
    real_client = httpx.Client

    def fake_client(**kwargs: object) -> httpx.Client:
        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request.headers["Authorization"])
            return httpx.Response(200, json={})

        return real_client(transport=httpx.MockTransport(handler), **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(httpx, "Client", fake_client)
    for_repo = app_clients.repo_clients(1, pem, "https://api.example")
    gh = for_repo("acme/widget")
    gh.get("/repos/acme/widget")
    for_repo("acme/widget").get("/repos/acme/widget")
    assert for_repo("acme/widget") is gh
    assert seen == ["token tok-1", "token tok-2"]


def _clients(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, answer: dict[str, int]) -> tuple[list[str], list[str]]:
    """A client whose tokens come from `issued`; GitHub answers each token with `answer[token]` (200 if absent)."""
    issued = iter(["old", "new", "newer"])
    minted: list[str] = []
    forgotten: list[str] = []

    def token_for(_self: InstallationTokens, repo: str) -> str:
        minted.append(token := next(issued))
        return token

    monkeypatch.setattr(InstallationTokens, "token_for", token_for)
    monkeypatch.setattr(InstallationTokens, "forget", lambda _self, repo: forgotten.append(repo))
    real_client = httpx.Client

    def fake_client(**kwargs: object) -> httpx.Client:
        def handler(request: httpx.Request) -> httpx.Response:
            token = request.headers["Authorization"].removeprefix("token ")
            return httpx.Response(answer.get(token, 200), json={"token": token})

        return real_client(transport=httpx.MockTransport(handler), **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(httpx, "Client", fake_client)
    return minted, forgotten


def test_a_401_is_retried_once_with_a_fresh_token(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """After an App reinstall the cached token is refused: the request is sent again once with a new token, so a
    waiting run's poll does not end the run (internal_error)."""
    minted, forgotten = _clients(monkeypatch, tmp_path, {"old": 401})
    gh = app_clients.repo_clients(1, tmp_path / "app.pem", "https://api.example")("acme/widget")
    assert gh.get("/repos/acme/widget/pulls/7") == {"token": "new"}
    assert gh.post("/repos/acme/widget/issues/7/comments", {"body": "x"}) == {"token": "newer"}
    assert minted == ["old", "new", "newer"]
    assert forgotten == ["acme/widget"]


def test_a_second_401_is_not_retried_again(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    minted, forgotten = _clients(monkeypatch, tmp_path, {"old": 401, "new": 401})
    gh = app_clients.repo_clients(1, tmp_path / "app.pem", "https://api.example")("acme/widget")
    with pytest.raises(RequestRejectedError, match="401"):
        gh.get("/repos/acme/widget/pulls/7")
    assert minted == ["old", "new"]
    assert forgotten == ["acme/widget", "acme/widget"]
