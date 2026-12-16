"""POST /webhooks/github: verify, store in the inbox, answer fast. Routing happens in the worker, not here.

The signature is checked on the raw body before any database access: an unsigned or forged request never opens a
Postgres connection. A signed one opens one connection on a worker thread (with a connect timeout), stores the
delivery and closes it, so at most one connection per worker thread is open for deliveries at a time.
"""

import json
from collections.abc import Callable
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.concurrency import run_in_threadpool

from ddra.core.config import Settings
from ddra.github.signature import valid_signature

router = APIRouter()
MAX_BODY = 5 * 1024 * 1024  # GitHub caps a delivery at 25 MB; a pull_request payload is far smaller
Store = Callable[[str, str, dict[str, Any]], bool]  # (delivery_id, event, payload) -> True if new


def get_settings() -> Settings:
    return Settings()


def get_store() -> Store:  # replaced by the app factory (ddra.app.main): opens a connection only when called
    raise NotImplementedError


def get_nudge() -> Callable[[], None]:  # replaced by the app factory: asks the drain loop for a pass now
    return lambda: None


async def read_capped(request: Request, limit: int) -> bytes:
    """The body, refused by its declared Content-Length before reading, then read as a stream that stops at `limit`."""
    declared = request.headers.get("content-length")
    if declared is not None:
        if not declared.isdigit():
            raise HTTPException(400, "bad content-length")
        if int(declared) > limit:
            raise HTTPException(413, "payload too large")
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > limit:
            raise HTTPException(413, "payload too large")
        chunks.append(chunk)
    return b"".join(chunks)


@router.post("/webhooks/github", status_code=202)
async def receive(
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
    store: Annotated[Store, Depends(get_store)],
    nudge: Annotated[Callable[[], None], Depends(get_nudge)],
    x_github_event: Annotated[str, Header()],
    x_github_delivery: Annotated[str, Header()],
    x_hub_signature_256: Annotated[str | None, Header()] = None,
) -> dict[str, Any]:
    body = await read_capped(request, MAX_BODY)
    secret = settings.webhook_secret.get_secret_value() if settings.webhook_secret else ""
    if not secret or not valid_signature(secret, body, x_hub_signature_256):
        raise HTTPException(401, "bad signature")
    try:
        payload = json.loads(body)
    except ValueError:  # also bad UTF-8 (UnicodeDecodeError is a ValueError)
        raise HTTPException(400, "body is not JSON") from None
    if not isinstance(payload, dict):
        raise HTTPException(400, "body is not a JSON object")
    new = await run_in_threadpool(store, x_github_delivery, x_github_event, payload)
    if new:
        nudge()
    return {"stored": new}
