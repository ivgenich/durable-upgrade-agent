"""Each request carries the current installation token; one client per repo is reused."""

from pathlib import Path

import httpx
import pytest

from ddra.github import app_clients
from ddra.github.app_auth import InstallationTokens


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
