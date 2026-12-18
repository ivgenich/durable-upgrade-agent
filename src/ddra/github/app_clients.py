"""One GitHub client per repo, authenticated as the App's installation with a token scoped to that repo only.

The token is attached per request, so a long wait never sends an expired one (InstallationTokens refreshes it). A 401
answer drops the repo's token and installation id, so the next request mints a new one (after a reinstall, say).
"""

from collections.abc import Callable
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

            def sign(request: httpx.Request) -> httpx.Request:
                request.headers["Authorization"] = f"token {tokens.token_for(repo)}"
                return request

            def revoked(response: httpx.Response) -> None:
                if response.status_code == 401:  # the token was revoked (an uninstall, say): mint a new one next time
                    tokens.forget(repo)

            http = httpx.Client(
                auth=sign,
                headers={"Accept": "application/vnd.github+json"},
                timeout=30,
                event_hooks={"response": [revoked]},
            )
            cache[repo] = GitHubClient(http, api_url)
        return cache[repo]

    return for_repo, tokens.account_id


def repo_clients(app_id: int, key: Path | SecretStr, api_url: str = DEFAULT_API) -> Callable[[str], GitHubClient]:
    """`key`: the App's .pem path, or the PEM itself (from the Keychain)."""
    return app_access(app_id, key, api_url)[0]
