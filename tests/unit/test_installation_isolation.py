"""Credentials stay with their installation: each repo's requests carry a token its own installation issued, scoped
to that repo alone, and no repo's client ever sends another repo's token (github/app_clients.py, app_auth.py)."""

import json
from pathlib import Path

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from ddra.github import app_clients

INSTALLS = {"acme/widget": 7, "acme/docs": 7, "other/tool": 9}  # two accounts, two installations


def _pem(tmp_path: Path) -> Path:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    path = tmp_path / "app.pem"
    path.write_bytes(
        key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    )
    return path


class GitHub:
    """Issues `tok-<installation>-<repo name>` and records which token reached which repo's API."""

    def __init__(self) -> None:
        self.issued: list[tuple[int, list[str]]] = []
        self.used: list[tuple[str, str]] = []  # (repo the request was for, Authorization)

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        for repo, install in INSTALLS.items():
            if path == f"/repos/{repo}/installation":
                return httpx.Response(200, json={"id": install})
        if path.startswith("/app/installations/") and path.endswith("/access_tokens"):
            install = int(path.split("/")[3])
            names = json.loads(request.content)["repositories"]
            self.issued.append((install, names))
            body = {"token": f"tok-{install}-{'+'.join(names)}", "expires_at": "2099-01-01T00:00:00Z"}
            return httpx.Response(201, json=body)
        repo = "/".join(path.split("/")[2:4])
        self.used.append((repo, request.headers.get("Authorization", "")))
        return httpx.Response(200, json={})


@pytest.fixture
def github(monkeypatch: pytest.MonkeyPatch) -> GitHub:
    fake = GitHub()
    real_client = httpx.Client

    def client(**kwargs: object) -> httpx.Client:
        return real_client(transport=httpx.MockTransport(fake.handle), **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(httpx, "Client", client)
    return fake


def test_each_repo_uses_a_token_from_its_own_installation_scoped_to_it(tmp_path: Path, github: GitHub) -> None:
    for_repo = app_clients.repo_clients(1, _pem(tmp_path), "https://api.example")
    for repo in ["acme/widget", "other/tool", "acme/docs", "other/tool", "acme/widget"]:  # interleaved
        for_repo(repo).get(f"/repos/{repo}/pulls/1")
    assert sorted(github.issued) == [(7, ["docs"]), (7, ["widget"]), (9, ["tool"])]  # one each, cached after
    assert github.used == [
        ("acme/widget", "token tok-7-widget"),
        ("other/tool", "token tok-9-tool"),
        ("acme/docs", "token tok-7-docs"),
        ("other/tool", "token tok-9-tool"),
        ("acme/widget", "token tok-7-widget"),
    ]


def test_a_client_never_sends_its_token_to_another_installations_repo(tmp_path: Path, github: GitHub) -> None:
    """A request a run builds for the wrong repo still carries only its own repo's token, which GitHub scopes to
    that repo: it cannot act on the other installation's repo."""
    for_repo = app_clients.repo_clients(1, _pem(tmp_path), "https://api.example")
    for_repo("acme/widget").get("/repos/other/tool/pulls/1")
    assert github.used == [("other/tool", "token tok-7-widget")]
    assert github.issued == [(7, ["widget"])]  # installation 9 never issued a token for acme's client


def test_the_installation_id_is_the_one_github_names_for_the_repo(tmp_path: Path, github: GitHub) -> None:
    for_repo, installation_of = app_clients.app_access(1, _pem(tmp_path), "https://api.example")
    assert [installation_of(r) for r in ("acme/widget", "acme/docs", "other/tool")] == [7, 7, 9]
    for_repo("other/tool").get("/repos/other/tool/pulls/1")
    assert github.issued == [(9, ["tool"])]  # the same lookup the token mint uses
