"""The real reader, against a mock GitHub: GETs only, plus the token mint; the repo token is scoped to the repo."""

import base64
import json
from typing import Any

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from pydantic import SecretStr

from ddra.admin.doctor.github_read import AppReader

REPO = "acme/widget"


def _pem() -> SecretStr:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    ).decode()
    return SecretStr(pem)


def _github(seen: list[tuple[str, str, str]], installed: bool = True) -> Any:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        seen.append((request.method, path, request.headers.get("Authorization", "").split(" ")[0]))
        if path == f"/repos/{REPO}/installation":
            if not installed:
                return httpx.Response(404, json={"message": "Not Found"})
            return httpx.Response(200, json={"id": 5, "account": {"id": 9, "login": "acme"}, "permissions": {}})
        if path == "/app/installations/5/access_tokens":
            assert json.loads(request.content) == {"repositories": ["widget"]}
            return httpx.Response(201, json={"token": "t", "expires_at": "2099-01-01T00:00:00Z"})
        if path == f"/repos/{REPO}":
            return httpx.Response(200, json={"full_name": "Acme/Widget", "default_branch": "main"})
        if path == f"/repos/{REPO}/contents/yarn.lock":
            content = base64.b64encode(b"# yarn lockfile v1\n").decode()
            return httpx.Response(200, json={"type": "file", "size": 19, "encoding": "base64", "content": content})
        if path == f"/repos/{REPO}/contents/missing":
            return httpx.Response(404, json={"message": "Not Found"})
        if path == f"/repos/{REPO}/git/trees/main":
            return httpx.Response(200, json={"tree": [{"path": "a", "type": "blob", "mode": "100644"}]})
        if path == f"/repos/{REPO}/pulls":
            return httpx.Response(200, json=[{"number": 1}])
        if path == "/user/7":
            return httpx.Response(200, json={"login": "alice", "id": 7})
        if path == f"/repos/{REPO}/collaborators/alice/permission":
            return httpx.Response(200, json={"permission": "write", "role_name": "write"})
        return httpx.Response(404, json={})

    return handler


@pytest.fixture
def mock_http(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str, str]]:
    seen: list[tuple[str, str, str]] = []
    real = httpx.Client

    def client(**kwargs: object) -> httpx.Client:
        return real(transport=httpx.MockTransport(_github(seen)), **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(httpx, "Client", client)
    return seen


def test_reads_are_gets_and_the_only_post_is_the_token_mint(mock_http: list[tuple[str, str, str]]) -> None:
    reader = AppReader(1, _pem(), "https://api.example")
    assert reader.installation(REPO) is not None
    assert reader.repository(REPO)["full_name"] == "Acme/Widget"
    assert reader.file(REPO, "yarn.lock", "main") == b"# yarn lockfile v1\n"
    assert reader.file(REPO, "missing", "main") is None
    assert reader.tree(REPO, "main") == ([{"path": "a", "type": "blob", "mode": "100644"}], False)
    assert reader.open_pulls(REPO) == [{"number": 1}]
    assert reader.user(REPO, 7) == {"login": "alice", "id": 7}
    assert reader.can_write(REPO, "alice")
    posts = [(m, p) for m, p, _ in mock_http if m != "GET"]
    assert posts == [("POST", "/app/installations/5/access_tokens")]
    # The installation lookup is signed with the App's JWT; repo reads carry the repo-scoped token.
    assert ("GET", f"/repos/{REPO}/installation", "Bearer") in mock_http
    assert ("GET", f"/repos/{REPO}", "token") in mock_http


def test_not_installed_is_none(monkeypatch: pytest.MonkeyPatch) -> None:
    real = httpx.Client
    seen: list[tuple[str, str, str]] = []
    monkeypatch.setattr(
        httpx,
        "Client",
        lambda **kw: real(transport=httpx.MockTransport(_github(seen, installed=False)), **kw),
    )
    assert AppReader(1, _pem(), "https://api.example").installation(REPO) is None
