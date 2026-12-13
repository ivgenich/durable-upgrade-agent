"""The same fake as a plain ASGI app, so it can run out of process and outlive a SIGKILLed service.

GitHub routes are served at the same paths as api.github.com (/graphql, /repos/...), without a host.
Control routes live under /_fake/ (see control.py). A response dropped after apply cannot surface as a
client-side exception across a real socket, so the server holds the request for `hang_seconds` (the client's
read timeout should fire first), then answers 504.
"""

import asyncio
import json
import urllib.parse
from collections.abc import Awaitable, Callable, MutableMapping
from typing import Any

import httpx

from tests.fakes import control
from tests.fakes.server import FakeGitHub

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]

GATEWAY_TIMEOUT = {"message": "We couldn't respond to your request in time. Sorry about that. Please try resubmitting."}


class FakeGitHubASGI:
    def __init__(self, fake: FakeGitHub | None = None) -> None:
        self.fake = fake or FakeGitHub()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            await self._lifespan(receive, send)
        elif scope["type"] == "http":
            await self._http(scope, receive, send)

    @staticmethod
    async def _lifespan(receive: Receive, send: Send) -> None:
        while True:
            message = await receive()
            if message["type"] == "lifespan.startup":
                await send({"type": "lifespan.startup.complete"})
            elif message["type"] == "lifespan.shutdown":
                await send({"type": "lifespan.shutdown.complete"})
                return

    @staticmethod
    async def _body(receive: Receive) -> bytes:
        chunks: list[bytes] = []
        while True:
            message = await receive()
            chunks.append(message.get("body", b""))
            if not message.get("more_body", False):
                return b"".join(chunks)

    async def _http(self, scope: Scope, receive: Receive, send: Send) -> None:
        body = await self._body(receive)
        method, path = scope["method"], scope["path"]
        if path.startswith(control.PREFIX):
            query = dict(urllib.parse.parse_qsl(scope.get("query_string", b"").decode()))
            status, data = control.handle(self.fake, method, path, json.loads(body) if body else None, query)
            await self._send(send, status, b"" if data is None else json.dumps(data).encode(), [])
            return
        query = scope.get("query_string", b"").decode()
        headers = [(k.decode(), v.decode()) for k, v in scope.get("headers", [])]
        request = httpx.Request(
            method, f"http://fake{path}" + (f"?{query}" if query else ""), headers=headers, content=body
        )
        try:
            response = self.fake.handle(request)
        except httpx.TransportError:
            rule = self.fake.last_dropped
            await asyncio.sleep(rule.hang_seconds if rule else 30.0)
            await self._send(send, 504, json.dumps(GATEWAY_TIMEOUT).encode(), [])
            return
        await self._send(send, response.status_code, response.content, list(response.headers.items()))

    @staticmethod
    async def _send(send: Send, status: int, content: bytes, headers: list[tuple[str, str]]) -> None:
        skip = {"content-length", "transfer-encoding"}
        raw = [(k.encode(), v.encode()) for k, v in headers if k.lower() not in skip]
        if not any(k == b"content-type" for k, _ in raw):
            raw.append((b"content-type", b"application/json; charset=utf-8"))
        raw.append((b"content-length", str(len(content)).encode()))
        await send({"type": "http.response.start", "status": status, "headers": raw})
        await send({"type": "http.response.body", "body": content})
