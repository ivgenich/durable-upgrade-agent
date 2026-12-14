"""The webhook endpoint refuses oversized bodies before reading them, and reads others as a capped stream."""

import asyncio
from collections.abc import Iterator

import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient
from pydantic import SecretStr

from ddra.app import webhooks
from ddra.app.webhooks import read_capped
from ddra.core.config import Settings

HEADERS = {"X-GitHub-Event": "ping", "X-GitHub-Delivery": "d1", "X-Hub-Signature-256": "sha256=00"}


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setattr(webhooks, "MAX_BODY", 100)
    app = FastAPI()
    app.include_router(webhooks.router)
    app.dependency_overrides[webhooks.get_settings] = lambda: Settings.model_construct(webhook_secret=SecretStr("s"))
    app.dependency_overrides[webhooks.get_conn] = lambda: None
    with TestClient(app) as c:
        yield c


def test_declared_oversized_body_is_refused(client: TestClient) -> None:
    assert client.post("/webhooks/github", content=b"x" * 101, headers=HEADERS).status_code == 413


def test_small_body_reaches_the_signature_check(client: TestClient) -> None:
    assert client.post("/webhooks/github", content=b"{}", headers=HEADERS).status_code == 401


def test_chunked_body_without_length_is_capped(client: TestClient) -> None:
    def chunks() -> Iterator[bytes]:
        for _ in range(20):
            yield b"x" * 10

    assert client.post("/webhooks/github", content=chunks(), headers=HEADERS).status_code == 413


async def _read(chunks: list[bytes], headers: list[tuple[bytes, bytes]]) -> bytes:
    pending = list(chunks)

    async def receive() -> dict[str, object]:
        body = pending.pop(0) if pending else b""
        return {"type": "http.request", "body": body, "more_body": bool(pending)}

    return await read_capped(Request({"type": "http", "method": "POST", "headers": headers}, receive), 100)


@pytest.mark.parametrize(
    ("headers", "chunks", "status"),
    [
        ([(b"content-length", b"999")], [b"never read"], 413),
        ([(b"content-length", b"-1")], [], 400),
        ([(b"content-length", b"5")], [b"x" * 60, b"x" * 60], 413),  # a lying length is caught by the stream cap
        ([], [b"x" * 60, b"x" * 60], 413),
    ],
)
def test_read_capped_refuses(headers: list[tuple[bytes, bytes]], chunks: list[bytes], status: int) -> None:
    with pytest.raises(HTTPException) as exc:
        asyncio.run(_read(chunks, headers))
    assert exc.value.status_code == status


def test_read_capped_returns_a_small_body() -> None:
    assert asyncio.run(_read([b"ab", b"cd"], [(b"content-length", b"4")])) == b"abcd"
