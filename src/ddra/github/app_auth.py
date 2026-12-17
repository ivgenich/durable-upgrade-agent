"""GitHub App auth: a 9-minute RS256 JWT, exchanged for a 1-hour installation token scoped to one repo.

The private key is a file path or, from the macOS Keychain, the PEM text itself (a SecretStr). It is never logged,
and the token is cached until 5 minutes before expiry.
"""

import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import jwt
from pydantic import SecretStr

from ddra.github.client import GitHubClient
from ddra.github.errors import RequestRejectedError

JWT_TTL_S = 540
REFRESH_MARGIN_S = 300


def app_jwt(app_id: int, private_key_pem: str, now: float | None = None) -> str:
    issued = int(now if now is not None else time.time()) - 60  # allow for clock drift
    return jwt.encode({"iat": issued, "exp": issued + JWT_TTL_S, "iss": str(app_id)}, private_key_pem, "RS256")


@dataclass
class InstallationTokens:
    app_id: int
    private_key: Path | SecretStr
    gh: GitHubClient  # an unauthenticated client; the JWT is passed per request
    _cache: dict[str, tuple[str, float]] = field(default_factory=dict, repr=False)
    _installs: dict[str, int] = field(default_factory=dict, repr=False)

    def _pem(self) -> str:
        key = self.private_key
        return key.get_secret_value() if isinstance(key, SecretStr) else key.read_text()

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {app_jwt(self.app_id, self._pem())}"}

    def installation_id(self, repo: str) -> int:
        """The installation that holds `repo`, as GitHub says. Kept only as long as the repo's token: when the
        token is renewed, or a token request fails, GitHub is asked again (the App may have been reinstalled)."""
        if repo not in self._installs:
            install = self.gh.get_with_headers(f"/repos/{repo}/installation", self._headers())
            self._installs[repo] = int(install["id"])
        return self._installs[repo]

    def forget(self, repo: str) -> None:
        """Drop the repo's token and installation id: GitHub refused the token (401)."""
        self._cache.pop(repo, None)
        self._installs.pop(repo, None)

    def token_for(self, repo: str) -> str:
        """A token of the installation that holds `repo`, scoped to that one repo."""
        cached = self._cache.get(repo)
        if cached and cached[1] - time.time() > REFRESH_MARGIN_S:
            return cached[0]
        self._installs.pop(repo, None)  # a new token: ask again which installation holds the repo
        try:
            return self._mint(repo)
        except RequestRejectedError:
            # A definite refusal: the cached installation may be gone (uninstalled, reinstalled under a new id).
            # Ask GitHub again, and try once more only if it names another installation.
            before = self._installs.pop(repo, None)
            if self.installation_id(repo) == before:
                raise
            return self._mint(repo)

    def _mint(self, repo: str) -> str:
        install = self.installation_id(repo)
        body = {"repositories": [repo.split("/", 1)[1]]}
        resp = self.gh.post_with_headers(f"/app/installations/{install}/access_tokens", body, self._headers())
        expires = datetime.fromisoformat(resp["expires_at"].replace("Z", "+00:00")).timestamp()
        self._cache[repo] = (resp["token"], expires)
        return str(resp["token"])
