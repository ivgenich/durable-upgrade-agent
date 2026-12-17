"""One GitHub client per repo, authenticated as the App's installation with a token scoped to that repo only.

The token is attached per request, so a long wait never sends an expired one (InstallationTokens refreshes it).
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
    """(repo -> its client, repo -> its installation id), sharing one token mint. `key`: the App's .pem path, or the
    PEM itself (from the Keychain)."""
    tokens = InstallationTokens(app_id, key, GitHubClient(httpx.Client(timeout=30), api_url))
    cache: dict[str, GitHubClient] = {}

    def for_repo(repo: str) -> GitHubClient:
        if repo not in cache:

            def sign(request: httpx.Request) -> httpx.Request:
                request.headers["Authorization"] = f"token {tokens.token_for(repo)}"
                return request

            http = httpx.Client(auth=sign, headers={"Accept": "application/vnd.github+json"}, timeout=30)
            cache[repo] = GitHubClient(http, api_url)
        return cache[repo]

    return for_repo, tokens.installation_id


def repo_clients(app_id: int, key: Path | SecretStr, api_url: str = DEFAULT_API) -> Callable[[str], GitHubClient]:
    """`key`: the App's .pem path, or the PEM itself (from the Keychain)."""
    return app_access(app_id, key, api_url)[0]
