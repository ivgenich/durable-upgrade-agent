"""The webhook endpoint refuses oversized bodies before reading them, reads others as a capped stream, checks the
signature before any database access, and answers 400 to a signed body that is not a JSON object."""

import asyncio
import hashlib
import hmac
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient
from pydantic import SecretStr

from ddra.app import main, webhooks
from ddra.app.webhooks import read_capped
from ddra.core.config import Settings
from ddra.storage import inbox

HEADERS = {"X-GitHub-Event": "ping", "X-GitHub-Delivery": "d1", "X-Hub-Signature-256": "sha256=00"}
STORED: list[tuple[str, str, dict[str, Any]]] = []


def _store(delivery_id: str, event: str, payload: dict[str, Any]) -> bool:
    STORED.append((delivery_id, event, payload))
    return True


def _signed(body: bytes) -> dict[str, str]:
    digest = hmac.new(b"s", body, hashlib.sha256).hexdigest()
    return HEADERS | {"X-Hub-Signature-256": f"sha256={digest}"}


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setattr(webhooks, "MAX_BODY", 100)
    STORED.clear()
    app = FastAPI()
    app.include_router(webhooks.router)
    app.dependency_overrides[webhooks.get_settings] = lambda: Settings.model_construct(webhook_secret=SecretStr("s"))
    app.dependency_overrides[webhooks.get_store] = lambda: _store  # each call is a database write
    with TestClient(app) as c:
        yield c


def test_declared_oversized_body_is_refused(client: TestClient) -> None:
    assert client.post("/webhooks/github", content=b"x" * 101, headers=HEADERS).status_code == 413


def test_small_body_reaches_the_signature_check(client: TestClient) -> None:
    assert client.post("/webhooks/github", content=b"{}", headers=HEADERS).status_code == 401


def test_an_unsigned_request_never_reaches_the_database(client: TestClient) -> None:
    unsigned = {k: v for k, v in HEADERS.items() if k != "X-Hub-Signature-256"}
    assert client.post("/webhooks/github", content=b"{}", headers=unsigned).status_code == 401
    assert client.post("/webhooks/github", content=b"{}", headers=HEADERS).status_code == 401
    assert STORED == []


def test_a_signed_object_is_stored(client: TestClient) -> None:
    response = client.post("/webhooks/github", content=b'{"zen": "x"}', headers=_signed(b'{"zen": "x"}'))
    assert (response.status_code, response.json()) == (202, {"stored": True})
    assert STORED == [("d1", "ping", {"zen": "x"})]


@pytest.mark.parametrize("body", [b"not json", b"\xff\xfe", b"[1, 2]", b'"text"', b"null"])
def test_a_signed_body_that_is_not_a_json_object_is_400(client: TestClient, body: bytes) -> None:
    assert client.post("/webhooks/github", content=body, headers=_signed(body)).status_code == 400
    assert STORED == []


def test_the_service_store_connects_with_a_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    class _Conn:
        def __enter__(self) -> _Conn:
            return self

        def __exit__(self, *_exc: object) -> None:
            seen["closed"] = True

    def fake_connect(url: str, *, connect_timeout: int | None = None) -> _Conn:
        seen["timeout"] = connect_timeout
        return _Conn()

    monkeypatch.setattr(main, "connect", fake_connect)
    monkeypatch.setattr(inbox, "store", lambda conn, **kw: kw["delivery_id"] == "d1")
    assert main._inbox_store("postgresql://unused")("d1", "ping", {}) is True
    assert seen == {"timeout": main.WEBHOOK_CONNECT_TIMEOUT_S, "closed": True}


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


class _NoEngine:
    def launch(self) -> None: ...
    def start(self, run_id: str) -> None: ...
    def wake(self, run_id: str) -> None: ...
    def status(self, run_id: str) -> str | None:
        return None

    def shutdown(self) -> None: ...


def test_the_service_wiring_opens_no_connection_for_an_unsigned_request(monkeypatch: pytest.MonkeyPatch) -> None:
    """Through create_app's own wiring (no stubbed store): an unsigned request is 401 with no connect attempt; a
    signed one tries to connect, with the timeout. The lifespan (which needs Postgres) is not run."""
    attempts: list[int | None] = []

    def refuse(url: str, *, connect_timeout: int | None = None) -> None:
        attempts.append(connect_timeout)
        raise ConnectionError("no database in this test")

    monkeypatch.setattr(main, "connect", refuse)
    no_files = (Path(__file__).parent / "does-not-exist.env",)
    cfg = Settings(  # type: ignore[call-arg]
        _env_file=no_files, database_url="postgresql://u:p@127.0.0.1:1/none", webhook_secret=SecretStr("s")
    )
    client = TestClient(main.create_app(cfg, engine=_NoEngine()), raise_server_exceptions=False)
    unsigned = {k: v for k, v in HEADERS.items() if k != "X-Hub-Signature-256"}
    assert client.post("/webhooks/github", content=b"{}", headers=unsigned).status_code == 401
    assert client.post("/webhooks/github", content=b"{}", headers=HEADERS).status_code == 401
    assert attempts == []
    assert client.post("/webhooks/github", content=b"{}", headers=_signed(b"{}")).status_code == 500
    assert attempts == [main.WEBHOOK_CONNECT_TIMEOUT_S]
