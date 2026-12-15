"""The proxy's allowlist and log, without Docker: the decision table, the log parser, and the program refusing
requests over a real local socket (no request here reaches the internet)."""

import asyncio
import json

import pytest

from ddra.sandbox.egress import proxy_program
from ddra.sandbox.egress.proxy_program import refusal, split_target
from ddra.sandbox.egress.records import EgressRecord, parse_log
from tests.tls_hello import client_hello


@pytest.mark.parametrize(
    ("method", "target", "reason"),
    [
        ("CONNECT", "registry.npmjs.org:443", None),
        ("CONNECT", "registry.yarnpkg.com:443", None),  # the npm registry under the name yarn.lock files use
        ("CONNECT", "registry.yarnpkg.com:80", "port"),
        ("CONNECT", "yarnpkg.com:443", "host"),
        ("CONNECT", "evil.registry.yarnpkg.com:443", "host"),
        ("CONNECT", "registry.yarnpkg.com.evil.com:443", "host"),
        ("CONNECT", "repo.yarnpkg.com:443", "host"),  # Berry's own host: not needed, not allowed
        ("CONNECT", "example.com:443", "host"),
        ("CONNECT", "registry.npmjs.org:80", "port"),
        ("CONNECT", "registry.npmjs.org:4430", "port"),
        ("CONNECT", "registry.npmjs.org.:443", "host"),  # trailing dot: not the exact name
        ("CONNECT", "REGISTRY.NPMJS.ORG:443", "host"),
        ("CONNECT", "evil.registry.npmjs.org:443", "host"),
        ("CONNECT", "registry.npmjs.org.evil.com:443", "host"),
        ("CONNECT", "104.16.0.35:443", "ip-literal"),
        ("CONNECT", "2130706433:443", "ip-literal"),  # 127.0.0.1 as one number
        ("CONNECT", "[2606:4700::6810:1923]:443", "target"),
        ("CONNECT", "user@registry.npmjs.org:443", "target"),
        ("CONNECT", "registry.npmjs.org", "target"),
        ("CONNECT", "registry.npmjs.org:443/x", "target"),
        ("GET", "http://registry.npmjs.org/", "method"),
        ("GET", "registry.npmjs.org:443", "method"),
        ("connect", "registry.npmjs.org:443", "method"),
        ("POST", "https://registry.npmjs.org/-/npm/v1/security/audits", "method"),
    ],
)
def test_only_connect_to_the_registry_on_443_is_allowed(method: str, target: str, reason: str | None) -> None:
    assert refusal(method, target) == reason


def test_split_target_for_the_log() -> None:
    assert split_target("CONNECT", "example.com:443") == ("example.com", 443)
    assert split_target("GET", "http://registry.npmjs.org/x") == ("registry.npmjs.org", 80)
    assert split_target("GET", "http://example.com:8080/x") == ("example.com", 8080)


def test_parse_log_keeps_only_well_formed_request_records() -> None:
    good = {"event": "request", "time": "t", "host": "registry.npmjs.org", "port": 443, "allowed": True, "bytes": 9}
    refused = {**good, "host": "example.com", "allowed": False, "bytes": 0, "reason": "host"}
    lines = [
        json.dumps({"event": "ready", "time": "t", "port": 3128}),
        json.dumps(good),
        "Traceback (most recent call last):",
        json.dumps({**good, "port": "443"}),  # wrong type
        json.dumps({**good, "allowed": 1}),
        json.dumps({**good, "bytes": True}),
        json.dumps([good]),
        json.dumps(refused),
    ]
    assert parse_log("\n".join(lines)) == (
        EgressRecord("t", "registry.npmjs.org", 443, True, 9),
        EgressRecord("t", "example.com", 443, False, 0, "host"),
    )
    assert len(parse_log("\n".join([json.dumps(good)] * 10), max_records=3)) == 3


async def _ask(port: int, request: bytes) -> bytes:
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(request)
    await writer.drain()
    answer = await reader.read(200)
    writer.close()
    return answer


async def _refusals() -> list[bytes]:
    server = await asyncio.start_server(proxy_program.Proxy().handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    async with server:
        return [
            await _ask(port, b"CONNECT example.com:443 HTTP/1.1\r\nHost: example.com:443\r\n\r\n"),
            await _ask(port, b"CONNECT 104.16.0.35:443 HTTP/1.1\r\n\r\n"),
            await _ask(port, b"CONNECT registry.npmjs.org:80 HTTP/1.1\r\n\r\n"),
            await _ask(port, b"GET http://registry.npmjs.org/ HTTP/1.1\r\nHost: registry.npmjs.org\r\n\r\n"),
            await _ask(port, b"garbage\r\n\r\n"),
        ]


def test_program_refuses_over_a_socket_and_logs_each_request(capsys: pytest.CaptureFixture[str]) -> None:
    answers = asyncio.run(_refusals())
    assert [a.split(b"\r\n", 1)[0] for a in answers] == [
        b"HTTP/1.1 403 Forbidden",
        b"HTTP/1.1 403 Forbidden",
        b"HTTP/1.1 403 Forbidden",
        b"HTTP/1.1 405 Method Not Allowed",
        b"HTTP/1.1 400 Bad Request",
    ]
    records = parse_log(capsys.readouterr().out)
    assert [(r.host, r.port, r.allowed, r.reason) for r in records] == [
        ("example.com", 443, False, "host"),
        ("104.16.0.35", 443, False, "ip-literal"),
        ("registry.npmjs.org", 80, False, "port"),
        ("registry.npmjs.org", 80, False, "method"),
        ("", 0, False, "error:ValueError"),
    ]


def test_upstream_must_be_a_global_address(monkeypatch: pytest.MonkeyPatch) -> None:
    async def private(*_: object, **__: object) -> list[tuple[object, ...]]:
        return [(2, 1, 6, "", ("10.0.0.5", 443)), (2, 1, 6, "", ("169.254.169.254", 443))]

    async def resolve() -> str | None:
        monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", private)
        return await proxy_program._global_address("registry.npmjs.org", 443)

    assert asyncio.run(resolve()) is None


# npm opens many sockets at once and keeps idle ones open. A full proxy must make a new tunnel wait for a free
# slot (refusing it broke real installs with E403).

CONNECT = b"CONNECT registry.npmjs.org:443 HTTP/1.1\r\nHost: registry.npmjs.org:443\r\n\r\n"


def test_a_new_tunnel_waits_for_a_free_slot_instead_of_being_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(proxy_program, "MAX_TUNNELS", 1)
    monkeypatch.setattr(proxy_program, "SLOT_WAIT_S", 5)
    answers = asyncio.run(_with_fake_tunnel(monkeypatch, release_after_s=0.3))
    assert [a.split(b"\r\n", 1)[0] for a in answers] == [b"HTTP/1.1 200 Connection established"] * 2


def test_a_tunnel_is_refused_as_busy_only_after_the_slot_wait(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(proxy_program, "MAX_TUNNELS", 1)
    monkeypatch.setattr(proxy_program, "SLOT_WAIT_S", 0.2)
    answers = asyncio.run(_with_fake_tunnel(monkeypatch, release_after_s=0.6))
    assert answers[1].split(b"\r\n", 1)[0] == b"HTTP/1.1 403 Forbidden"
    assert [r.reason for r in parse_log(capsys.readouterr().out) if not r.allowed] == ["busy"]


async def _with_fake_tunnel(monkeypatch: pytest.MonkeyPatch, *, release_after_s: float) -> list[bytes]:
    gate = asyncio.Event()

    async def held_tunnel(_r: object, writer: asyncio.StreamWriter, *_: object) -> int:
        writer.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
        await writer.drain()
        await gate.wait()
        return 1

    monkeypatch.setattr(proxy_program, "_tunnel", held_tunnel)
    server = await asyncio.start_server(proxy_program.Proxy().handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    async with server:
        first = asyncio.create_task(_ask(port, CONNECT))
        await asyncio.sleep(0.1)
        second = asyncio.create_task(_ask(port, CONNECT))
        await asyncio.sleep(release_after_s)
        gate.set()
        return [await first, await second]


async def _download_through_proxy(monkeypatch: pytest.MonkeyPatch, *, send_s: float, chunks: int) -> tuple[int, float]:
    """An upstream that streams `chunks` pieces over `send_s` seconds to a client that sends nothing after CONNECT."""

    async def upstream(_r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        for _ in range(chunks):
            w.write(b"x" * 1000)
            await w.drain()
            await asyncio.sleep(send_s / chunks)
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
        start = asyncio.get_running_loop().time()
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.write(f"CONNECT registry.npmjs.org:{up_port} HTTP/1.1\r\n\r\n".encode())
        await writer.drain()
        await reader.readuntil(b"\r\n\r\n")
        writer.write(client_hello("registry.npmjs.org"))
        await writer.drain()
        got = len(await asyncio.wait_for(reader.read(), 10))
        writer.close()
        return got, asyncio.get_running_loop().time() - start


def test_a_long_one_way_download_is_not_cut_by_the_idle_timeout(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(proxy_program, "IDLE_TIMEOUT_S", 0.5)
    got, _ = asyncio.run(_download_through_proxy(monkeypatch, send_s=2.0, chunks=20))
    assert got == 20_000  # the client was silent for 2 s, four idle timeouts, but bytes kept flowing down


def test_a_tunnel_silent_both_ways_ends_after_the_idle_timeout(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(proxy_program, "IDLE_TIMEOUT_S", 0.3)
    # One chunk, then the upstream stays open and silent for 3 s.
    got, elapsed = asyncio.run(_download_through_proxy(monkeypatch, send_s=3.0, chunks=1))
    assert got == 1000
    assert elapsed < 1.5


def test_a_tunnel_has_an_overall_cap(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(proxy_program, "IDLE_TIMEOUT_S", 5.0)
    monkeypatch.setattr(proxy_program, "MAX_TUNNEL_S", 0.5)
    got, elapsed = asyncio.run(_download_through_proxy(monkeypatch, send_s=5.0, chunks=50))
    assert 0 < got < 50_000
    assert elapsed < 3


@pytest.mark.parametrize("error", [ConnectionRefusedError, OSError, TimeoutError])
def test_connect_tries_the_next_address_on_any_connect_error(monkeypatch: pytest.MonkeyPatch, error: type) -> None:
    tried: list[str] = []
    ok = (object(), object())

    async def fake_open(address: str, port: int) -> tuple[object, object]:
        tried.append(address)
        if address != "203.0.113.3":
            raise error("no")
        return ok

    monkeypatch.setattr(asyncio, "open_connection", fake_open)
    addresses = ["203.0.113.1", "203.0.113.2", "203.0.113.3"]

    async def connect() -> object:
        return await proxy_program._connect(addresses, 443, asyncio.Semaphore(1))

    got = asyncio.run(connect())
    assert got is ok
    assert tried == ["203.0.113.1", "203.0.113.2", "203.0.113.3"]


def test_addresses_alternate_families_so_the_first_tries_hold_both() -> None:
    v4 = [f"151.101.{i}.223" for i in range(4)]
    v6 = [f"2a04:4e42:{i}::223" for i in range(4)]
    for _ in range(200):
        got = proxy_program._interleaved_families(v6 + v4)
        assert sorted(got) == sorted(v4 + v6)
        first = got[: proxy_program.CONNECT_TRIES]
        assert any(":" in a for a in first)
        assert any(":" not in a for a in first)


def test_addresses_of_one_family_are_all_kept() -> None:
    v4 = ["203.0.113.1", "203.0.113.2", "203.0.113.3"]
    assert sorted(proxy_program._interleaved_families(v4)) == v4
