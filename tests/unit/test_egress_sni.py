"""R2-05: inside a CONNECT tunnel the TLS ClientHello must name the host the CONNECT named. Otherwise another site on
the registry's CDN addresses could be reached by naming it in SNI."""

import asyncio
import json

import pytest

from ddra.sandbox.egress import proxy_program
from ddra.sandbox.egress.proxy_program import server_name
from tests.tls_hello import client_hello


def test_server_name_reads_a_real_client_hello() -> None:
    assert server_name(client_hello("registry.npmjs.org")) == "registry.npmjs.org"
    assert server_name(client_hello("Files.PythonHosted.org")) == "files.pythonhosted.org"


@pytest.mark.parametrize(
    "data",
    [b"", b"GET / HTTP/1.1\r\n\r\n", b"\x16\x03\x01\x00\x05abc", b"\x17\x03\x03\x00\x01x"],
    ids=["empty", "plain_http", "truncated", "not_handshake"],
)
def test_server_name_is_none_for_anything_else(data: bytes) -> None:
    assert server_name(data) is None


def test_server_name_is_none_without_sni() -> None:
    assert server_name(client_hello(None)) is None


def test_a_client_hello_split_over_two_records_is_read() -> None:
    hello = client_hello("registry.npmjs.org")
    payload = hello[5:]
    cut = 40
    split = b"\x16\x03\x01" + cut.to_bytes(2, "big") + payload[:cut]
    split += b"\x16\x03\x01" + (len(payload) - cut).to_bytes(2, "big") + payload[cut:]
    assert server_name(split) == "registry.npmjs.org"

    async def read() -> bytes:
        reader = asyncio.StreamReader()
        reader.feed_data(split + b"after")
        return await proxy_program._read_client_hello(reader)

    assert asyncio.run(read()) == split  # stops at the end of the ClientHello


async def _through_proxy(monkeypatch: pytest.MonkeyPatch, hello: bytes) -> tuple[bytes, bytes]:
    """(what the client got back after the 200, what the upstream received)."""
    received = bytearray()

    async def upstream(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        received.extend(await r.read(len(hello)))
        w.write(b"server-bytes")
        await w.drain()
        w.close()

    up_server = await asyncio.start_server(upstream, "127.0.0.1", 0)
    up_port = up_server.sockets[0].getsockname()[1]

    async def local(*_: object) -> list[str]:
        return ["127.0.0.1"]

    monkeypatch.setattr(proxy_program, "_global_addresses", local)
    monkeypatch.setattr(proxy_program, "ALLOWED_PORT", up_port)
    proxy = await asyncio.start_server(proxy_program.Proxy().handle, "127.0.0.1", 0)
    port = proxy.sockets[0].getsockname()[1]
    async with up_server, proxy:
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.write(f"CONNECT registry.npmjs.org:{up_port} HTTP/1.1\r\n\r\n".encode())
        await writer.drain()
        await reader.readuntil(b"\r\n\r\n")
        writer.write(hello)
        await writer.drain()
        got = await asyncio.wait_for(reader.read(), 10)
        writer.close()
        await asyncio.sleep(0.05)
        return got, bytes(received)


def test_the_tunnel_carries_a_hello_for_the_connect_host(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    hello = client_hello("registry.npmjs.org")
    got, received = asyncio.run(_through_proxy(monkeypatch, hello))
    assert got == b"server-bytes"
    assert received == hello


@pytest.mark.parametrize("name", ["evil.example.com", "registry.yarnpkg.com", None])
def test_a_hello_for_another_server_is_closed_before_upstream(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], name: str | None
) -> None:
    got, received = asyncio.run(_through_proxy(monkeypatch, client_hello(name)))
    assert got == b""
    assert received == b""
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert {"allowed": False, "reason": "sni"}.items() <= lines[-1].items()
