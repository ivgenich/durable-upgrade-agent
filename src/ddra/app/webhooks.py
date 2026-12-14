"""POST /webhooks/github: verify, store in the inbox, answer fast. Routing happens in the worker, not here."""

import json
from collections.abc import Callable
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.concurrency import run_in_threadpool

from ddra.core.config import Settings
from ddra.github.signature import valid_signature
from ddra.publish.ledger import Conn
from ddra.storage import inbox

router = APIRouter()
MAX_BODY = 5 * 1024 * 1024


def get_settings() -> Settings:
    return Settings()


def get_conn() -> Conn:  # replaced by the app factory (ddra.app.main) with a per-request connection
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
    conn: Annotated[Conn, Depends(get_conn)],
    nudge: Annotated[Callable[[], None], Depends(get_nudge)],
    x_github_event: Annotated[str, Header()],
    x_github_delivery: Annotated[str, Header()],
    x_hub_signature_256: Annotated[str | None, Header()] = None,
) -> dict[str, Any]:
    body = await read_capped(request, MAX_BODY)
    secret = settings.webhook_secret.get_secret_value() if settings.webhook_secret else ""
    if not secret or not valid_signature(secret, body, x_hub_signature_256):
        raise HTTPException(401, "bad signature")
    payload = json.loads(body)
    new = await run_in_threadpool(
        inbox.store, conn, delivery_id=x_github_delivery, event=x_github_event, payload=payload
    )
    if new:
        nudge()
    return {"stored": new}
