"""Shared plumbing for route handlers: context, JSON responses and GitHub's error bodies."""

import json
import zlib
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx

from tests.fakes.github_state import GitHubState
from tests.fakes.journal import Journal

API = "https://api.github.com"
WEB = "https://github.com"
DOCS = "https://docs.github.com/rest"


@dataclass
class Ctx:
    state: GitHubState
    journal: Journal
    author: str  # login of the token's identity (the App's bot user in production)


Handler = Callable[[Ctx, httpx.Request, dict[str, str]], httpx.Response]


def json_response(status: int, body: Any, headers: dict[str, str] | None = None) -> httpx.Response:
    return httpx.Response(
        status,
        content=json.dumps(body).encode(),
        headers={"content-type": "application/json; charset=utf-8", **(headers or {})},
    )


def error(status: int, message: str) -> httpx.Response:
    return json_response(status, {"message": message, "documentation_url": DOCS, "status": str(status)})


def not_found() -> httpx.Response:
    return error(404, "Not Found")


def read_json(request: httpx.Request) -> Any:
    raw = request.read()
    return json.loads(raw) if raw else None


def page_of[T](request: httpx.Request, items: list[T]) -> list[T]:
    """The slice GitHub's `page`/`per_page` query (default 30, max 100) selects from a list endpoint."""
    per_page = min(int(request.url.params.get("per_page", "30")), 100)
    page = int(request.url.params.get("page", "1"))
    return items[(page - 1) * per_page : page * per_page]


# GitHub's numeric user ids. A login not set here gets a stable id from its name; a test sets one to model an
# account that took over a login another account gave up.
USER_IDS: dict[str, int] = {}


def user_id(login: str) -> int:
    return USER_IDS.get(login.lower(), zlib.crc32(login.lower().encode()) or 1)


def user(login: str) -> dict[str, Any]:
    return {"login": login, "id": user_id(login), "type": "Bot" if login.endswith("[bot]") else "User"}


def next_page(request: httpx.Request, total: int) -> dict[str, str]:
    """GitHub's `Link` header with rel="next" when the list has more pages than this one."""
    per_page = min(int(request.url.params.get("per_page", "30")), 100)
    page = int(request.url.params.get("page", "1"))
    if page * per_page >= total:
        return {}
    return {"link": f'<{request.url.copy_set_param("page", str(page + 1))}>; rel="next"'}
