"""The proxy's allowlist and log, without Docker: the decision table, the log parser, and the program refusing
requests over a real local socket (no request here reaches the internet)."""

import asyncio
import json

import pytest

from ddra.sandbox.egress import proxy_program
from ddra.sandbox.egress.proxy_program import refusal, split_target
from ddra.sandbox.egress.records import EgressRecord, parse_log


@pytest.mark.parametrize(
    ("method", "target", "reason"),
    [
        ("CONNECT", "registry.npmjs.org:443", None),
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
