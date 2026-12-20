"""One GitHub client per repo, authenticated as the App's installation with a token scoped to that repo only.

The token is attached per request, so a long wait never sends an expired one (InstallationTokens refreshes it). A 401
answer drops the repo's token and installation id, and the request is sent once more with a token minted afresh
(after a reinstall, say, the old token is refused while the new installation's works). A second 401 is returned
as it is. A 401 means GitHub did not act on the request, so sending it again is safe for a write too.
"""

from collections.abc import Callable, Generator
from pathlib import Path

import httpx
from pydantic import SecretStr

from ddra.github.app_auth import InstallationTokens
from ddra.github.client import DEFAULT_API, GitHubClient


def app_access(
    app_id: int, key: Path | SecretStr, api_url: str = DEFAULT_API
) -> tuple[Callable[[str], GitHubClient], Callable[[str], int]]:
    """(repo -> its client, repo -> the id of the account whose installation holds it), sharing one token mint and
    one installation lookup. `key`: the App's .pem path, or the PEM itself (from the Keychain)."""
    tokens = InstallationTokens(app_id, key, GitHubClient(httpx.Client(timeout=30), api_url))
    cache: dict[str, GitHubClient] = {}

    def for_repo(repo: str) -> GitHubClient:
        if repo not in cache:
            http = httpx.Client(
                auth=_InstallationAuth(tokens, repo), headers={"Accept": "application/vnd.github+json"}, timeout=30
            )
            cache[repo] = GitHubClient(http, api_url)
        return cache[repo]

    return for_repo, tokens.account_id


def repo_clients(app_id: int, key: Path | SecretStr, api_url: str = DEFAULT_API) -> Callable[[str], GitHubClient]:
    """`key`: the App's .pem path, or the PEM itself (from the Keychain)."""
    return app_access(app_id, key, api_url)[0]


class _InstallationAuth(httpx.Auth):
    """The repo's installation token on each request; on a 401, forget it and send the request once more."""

    def __init__(self, tokens: InstallationTokens, repo: str) -> None:
        self._tokens = tokens
        self._repo = repo

    def auth_flow(self, request: httpx.Request) -> Generator[httpx.Request, httpx.Response]:
        request.headers["Authorization"] = f"token {self._tokens.token_for(self._repo)}"
        response = yield request
        if response.status_code != 401:
            return
        self._tokens.forget(self._repo)  # revoked (an uninstall or reinstall, say): ask GitHub again
        request.headers["Authorization"] = f"token {self._tokens.token_for(self._repo)}"
        response = yield request
        if response.status_code == 401:
            self._tokens.forget(self._repo)  # so the next request mints again too
