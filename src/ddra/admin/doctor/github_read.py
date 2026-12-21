"""What doctor reads from GitHub, behind one small interface, so each check is tested against a fake.

The real reader uses the service's own App code: the installation lookup is signed with the App's JWT
(github/app_auth.py), and every repo read goes through the client with a token scoped to that one repo
(github/app_clients.py). Every call is a GET. The one POST is GitHub's token mint (POST
/app/installations/{id}/access_tokens), which the App client makes to get the repo-scoped token; it writes nothing
to the repo. The key and the tokens are never printed.
"""

import base64
from pathlib import Path
from typing import Any, Protocol

import httpx
from pydantic import SecretStr

from ddra.ecosystems.dispatch import MAX_FILE_BYTES
from ddra.github.app_auth import app_jwt
from ddra.github.app_clients import app_access
from ddra.github.client import GitHubClient
from ddra.github.errors import RequestRejectedError
from ddra.github.permissions import can_write


class Reader(Protocol):
    def installation(self, repo: str) -> dict[str, Any] | None:
        """The App's installation that holds `repo` (permissions, events, account), or None if none does."""

    def repository(self, repo: str) -> dict[str, Any]:
        """GET /repos/{repo}: full_name as GitHub spells it, default_branch, archived."""

    def tree(self, repo: str, ref: str) -> tuple[list[dict[str, Any]], bool]:
        """Every path of `ref` (path, type, mode), and whether GitHub cut the list short."""

    def file(self, repo: str, path: str, ref: str) -> bytes | None:
        """A file's bytes at `ref`, or None when it is not there (or not a regular file)."""

    def open_pulls(self, repo: str) -> list[dict[str, Any]]:
        """The open pull requests (one page of 100)."""

    def user(self, repo: str, user_id: int) -> dict[str, Any] | None:
        """GET /user/{id} (with `repo`'s token), or None if there is no such user."""

    def can_write(self, repo: str, login: str) -> bool:
        """Whether `login` has write access, as the service checks an approver (github/permissions.py)."""


def not_found(exc: RequestRejectedError, path: str = "") -> bool:
    """A 404 for `path` itself (when given): a 404 on the way, such as the token mint's, is an error."""
    return f"{path}: HTTP 404" in str(exc) if path else " HTTP 404" in str(exc)


class AppReader:
    """The real reader: the App's id and key, as ddra-serve has them."""

    def __init__(self, app_id: int, key: Path | SecretStr, api_url: str) -> None:
        self._app_id = app_id
        self._key = key
        self._jwt_client = GitHubClient(httpx.Client(timeout=30), api_url)
        self._for_repo = app_access(app_id, key, api_url)[0]

    def _pem(self) -> str:
        key = self._key
        return key.get_secret_value() if isinstance(key, SecretStr) else key.read_text()

    def _gh(self, repo: str) -> GitHubClient:
        return self._for_repo(repo)

    def installation(self, repo: str) -> dict[str, Any] | None:
        jwt = app_jwt(self._app_id, self._pem())
        headers = {"Authorization": f"Bearer {jwt}", "Accept": "application/vnd.github+json"}
        try:
            body = self._jwt_client.get_with_headers(f"/repos/{repo}/installation", headers)
        except RequestRejectedError as exc:
            if not_found(exc):
                return None
            raise
        return body if isinstance(body, dict) else None

    def repository(self, repo: str) -> dict[str, Any]:
        body = self._gh(repo).get(f"/repos/{repo}")
        return body if isinstance(body, dict) else {}

    def tree(self, repo: str, ref: str) -> tuple[list[dict[str, Any]], bool]:
        body = self._gh(repo).get(f"/repos/{repo}/git/trees/{ref}", recursive="1")
        if not isinstance(body, dict):
            return [], True
        entries = [e for e in body.get("tree") or [] if isinstance(e, dict)]
        return entries, bool(body.get("truncated"))

    def file(self, repo: str, path: str, ref: str) -> bytes | None:
        gh = self._gh(repo)
        try:
            body = gh.get(f"/repos/{repo}/contents/{path}", ref=ref)
        except RequestRejectedError as exc:
            if not_found(exc):
                return None
            raise
        if not isinstance(body, dict) or body.get("type") != "file" or int(body.get("size") or 0) > MAX_FILE_BYTES:
            return None
        if body.get("encoding") == "base64" and body.get("content"):
            return base64.b64decode(str(body["content"]))
        # Over 1 MB the contents API sends no content: the blob API sends it (up to 100 MB).
        blob = gh.get(f"/repos/{repo}/git/blobs/{body['sha']}")
        return base64.b64decode(str(blob.get("content") or "")) if isinstance(blob, dict) else None

    def open_pulls(self, repo: str) -> list[dict[str, Any]]:
        body = self._gh(repo).get(f"/repos/{repo}/pulls", state="open", per_page=100)
        return [p for p in body if isinstance(p, dict)] if isinstance(body, list) else []

    def user(self, repo: str, user_id: int) -> dict[str, Any] | None:
        try:
            body = self._gh(repo).get(f"/user/{user_id}")
        except RequestRejectedError as exc:
            if not_found(exc, f"GET /user/{user_id}"):
                return None
            raise
        return body if isinstance(body, dict) else None

    def can_write(self, repo: str, login: str) -> bool:
        return can_write(self._gh(repo), repo, login)
