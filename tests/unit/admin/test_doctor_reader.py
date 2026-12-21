"""The real reader, against a mock GitHub: GETs only, plus the token mint; the repo token is scoped to the repo."""

import base64
import io
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from pydantic import SecretStr

from ddra.admin.doctor import checks_app, run
from ddra.admin.doctor.github_read import AppReader
from ddra.github.errors import GitHubError
from tests.unit.admin.doctor_fakes import FakeGitHub, facts, settings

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


def _moved(seen: list[str], where: str) -> Any:
    """GitHub's 301 for a renamed or moved repo; httpx does not follow it."""

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        moved = {"message": "Moved Permanently", "url": "https://api.example/repositories/1"}
        if request.url.path == f"/repos/{REPO}/installation":
            if where == "installation":
                return httpx.Response(301, json=moved, headers={"Location": moved["url"]})
            return httpx.Response(200, json={"id": 5, "account": {"id": 9}})
        if request.url.path == "/app/installations/5/access_tokens":
            return httpx.Response(201, json={"token": "t", "expires_at": "2099-01-01T00:00:00Z"})
        return httpx.Response(301, json=moved, headers={"Location": moved["url"]})

    return handler


@pytest.mark.parametrize("where", ["installation", "repo"])
def test_a_301_for_a_moved_repo_is_said_not_taken_for_the_repo(monkeypatch: pytest.MonkeyPatch, where: str) -> None:
    real = httpx.Client
    seen: list[str] = []
    monkeypatch.setattr(httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(_moved(seen, where)), **kw))
    f = facts(AppReader(1, _pem(), "https://api.example"), repo=REPO)
    if where == "installation":
        line = checks_app.installed(f)
        assert line.status == "FAIL"
        assert "renamed or transferred" in line.why
        assert "new name" in line.fix
    else:
        assert checks_app.installed(f).status == "OK"
        line = checks_app.repo_access(f)
        assert line.status == "FAIL"
        assert "renamed or transferred" in line.why
        assert "new name" in line.fix


def test_an_unreadable_key_is_a_line_not_a_traceback(tmp_path: Path) -> None:
    reader = AppReader(1, tmp_path / "missing.pem", "https://api.example")
    code = run.main(
        REPO,
        as_json_output=False,
        settings=settings(),
        out=(out := io.StringIO()),
        reader=lambda _s: reader,
        policy=lambda s: (None, "x"),
        db=lambda _u: (None, "no db"),
    )
    assert code == 1
    assert "FAIL  installed" in out.getvalue()
    assert "service's own user" in out.getvalue()


def test_a_key_error_half_way_is_a_line(monkeypatch: pytest.MonkeyPatch) -> None:
    gh = FakeGitHub()

    def broken(_repo: str) -> list[dict[str, Any]]:
        raise PermissionError("app.pem: permission denied")

    monkeypatch.setattr(gh, "open_pulls", broken)
    lines = run.check_all(facts(gh))
    line = next(x for x in lines if x.check == "bump_prs")
    assert line.status == "WARN"
    assert "PermissionError" in line.why


def test_a_404_from_the_token_mint_is_not_a_missing_user(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without an installation the repo token cannot be made (HTTP 404 on another path): that is an error, never
    "no such GitHub user"."""
    real = httpx.Client
    seen: list[tuple[str, str, str]] = []
    monkeypatch.setattr(
        httpx,
        "Client",
        lambda **kw: real(transport=httpx.MockTransport(_github(seen, installed=False)), **kw),
    )
    with pytest.raises(GitHubError):
        AppReader(1, _pem(), "https://api.example").user(REPO, 7)
