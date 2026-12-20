"""Credentials stay with their installation: each repo's requests carry a token its own installation issued, scoped
to that repo alone, and no repo's client ever sends another repo's token (github/app_clients.py, app_auth.py)."""

import json
from pathlib import Path

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from ddra.github import app_clients
from ddra.github.errors import RequestRejectedError

INSTALLS = {"acme/widget": 7, "acme/docs": 7, "other/tool": 9}  # two accounts, two installations
ACCOUNTS = {"acme": 70, "other": 90}  # the account ids: a reinstall keeps them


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
        self.installs = dict(INSTALLS)
        self.gone: set[int] = set()  # installations removed (the App uninstalled)
        self.expires = "2099-01-01T00:00:00Z"
        self.lookups = 0
        self.reinstall_after_lookup: tuple[str, int] | None = None  # (repo, new id) once the next lookup answered
        self.revoked: set[str] = set()  # tokens GitHub no longer accepts

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        for repo, install in self.installs.items():
            if path == f"/repos/{repo}/installation":
                self.lookups += 1
                if self.reinstall_after_lookup and self.reinstall_after_lookup[0] == repo:
                    self.gone.add(install)
                    self.installs[repo] = self.reinstall_after_lookup[1]
                    self.reinstall_after_lookup = None
                owner = repo.split("/")[0]
                account = {"id": ACCOUNTS[owner], "login": owner}
                return httpx.Response(200, json={"id": install, "account": account})
        if path.startswith("/app/installations/") and path.endswith("/access_tokens"):
            install = int(path.split("/")[3])
            if install in self.gone:
                return httpx.Response(404, json={"message": "Not Found"})
            names = json.loads(request.content)["repositories"]
            self.issued.append((install, names))
            body = {"token": f"tok-{install}-{'+'.join(names)}", "expires_at": self.expires}
            return httpx.Response(201, json=body)
        repo = "/".join(path.split("/")[2:4])
        auth = request.headers.get("Authorization", "")
        self.used.append((repo, auth))
        if auth.removeprefix("token ") in self.revoked:
            return httpx.Response(401, json={"message": "Bad credentials"})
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


def test_the_account_id_is_the_one_github_names_for_the_repos_installation(tmp_path: Path, github: GitHub) -> None:
    for_repo, account_of = app_clients.app_access(1, _pem(tmp_path), "https://api.example")
    assert [account_of(r) for r in ("acme/widget", "acme/docs", "other/tool")] == [70, 70, 90]
    for_repo("other/tool").get("/repos/other/tool/pulls/1")
    assert github.issued == [(9, ["tool"])]  # the same lookup the token mint uses
    assert github.lookups == 4  # one per repo, and one more: a new token always asks GitHub again


def test_a_reinstalled_app_gets_its_new_installation_when_the_token_is_renewed(tmp_path: Path, github: GitHub) -> None:
    """The installation id is kept only as long as the repo's token: a renewed token asks GitHub again. The account
    id, which keys the spend cap, is the same before and after the reinstall."""
    github.expires = "2000-01-01T00:00:00Z"  # every token is already due for renewal
    for_repo, account_of = app_clients.app_access(1, _pem(tmp_path), "https://api.example")
    for_repo("acme/widget").get("/repos/acme/widget/pulls/1")
    assert account_of("acme/widget") == 70
    github.installs["acme/widget"] = 11  # uninstalled, then installed again: a new id
    for_repo("acme/widget").get("/repos/acme/widget/pulls/1")
    assert github.issued == [(7, ["widget"]), (11, ["widget"])]
    assert account_of("acme/widget") == 70  # the same account: the cap carries on


def test_a_refused_token_request_asks_for_the_installation_again(tmp_path: Path, github: GitHub) -> None:
    """The App is reinstalled between the lookup and the token request: the request is refused (404), the
    installation is asked for again, and the new one issues the token, with no restart."""
    for_repo = app_clients.repo_clients(1, _pem(tmp_path), "https://api.example")
    github.reinstall_after_lookup = ("acme/widget", 11)
    for_repo("acme/widget").get("/repos/acme/widget/pulls/1")
    assert github.lookups == 2
    assert github.issued == [(11, ["widget"])]
    assert github.used == [("acme/widget", "token tok-11-widget")]


def test_a_refusal_for_the_same_installation_is_raised(tmp_path: Path, github: GitHub) -> None:
    for_repo = app_clients.repo_clients(1, _pem(tmp_path), "https://api.example")
    github.gone.add(7)
    with pytest.raises(RequestRejectedError):
        for_repo("acme/widget").get("/repos/acme/widget/pulls/1")


def test_a_revoked_token_is_dropped_at_once(tmp_path: Path, github: GitHub) -> None:
    """Uninstalled and installed again: the cached token gets 401. The same request is sent again at once with a
    token minted from the new installation, with no wait for the old token's expiry and no error for the caller."""
    for_repo = app_clients.repo_clients(1, _pem(tmp_path), "https://api.example")
    for_repo("acme/widget").get("/repos/acme/widget/pulls/1")
    github.revoked.add("tok-7-widget")
    github.installs["acme/widget"] = 11
    github.gone.add(7)
    for_repo("acme/widget").get("/repos/acme/widget/pulls/1")
    assert github.used[-2:] == [("acme/widget", "token tok-7-widget"), ("acme/widget", "token tok-11-widget")]
    for_repo("acme/widget").get("/repos/acme/widget/pulls/1")
    assert github.used[-1] == ("acme/widget", "token tok-11-widget")


def test_a_lookup_without_an_account_id_raises_instead_of_guessing(
    tmp_path: Path, github: GitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No account id from GitHub: the round does not start (it would not know whose cap it spends). The token mint
    needs only the installation id and still works."""
    for_repo, account_of = app_clients.app_access(1, _pem(tmp_path), "https://api.example")
    monkeypatch.setitem(ACCOUNTS, "acme", 0)
    with pytest.raises(ValueError, match="no usable id"):
        account_of("acme/widget")
    for_repo("acme/widget").get("/repos/acme/widget/pulls/1")
    assert github.issued == [(7, ["widget"])]
