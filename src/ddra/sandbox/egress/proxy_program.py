"""Allowlisting HTTP CONNECT proxy. Standard library only: the host runs it as `python -I -B -c <this source>`.

Only `CONNECT <allowed host>:443` is tunnelled. By default that is registry.npmjs.org and registry.yarnpkg.com
(the second serves the same npm registry; yarn v1 writes it into yarn.lock `resolved` URLs and fetches exactly
those). The host can pass other host names as arguments instead (`python -c <source> pypi.org
files.pythonhosted.org` for a Python install). Exact host, port 443, no IP literals, no other method (a plain HTTP
request gets 405). The upstream address must be a global unicast one, so a poisoned DNS answer cannot turn the
tunnel towards the Docker host or a private network. Inside the tunnel, the client's first TLS message (the
ClientHello) must name the same host in its SNI field, or the tunnel is closed before a byte goes upstream: another
site served from the registry's CDN addresses cannot be reached by naming it there (a Host header inside the
encrypted stream is not seen). One JSON line per request goes to stdout, which the host reads with `docker logs`;
the first line is {"event": "ready"}.
"""

import asyncio
import contextlib
import ipaddress
import json
import random
import re
import socket
import sys
from datetime import UTC, datetime

ALLOWED_HOSTS = ("registry.npmjs.org", "registry.yarnpkg.com")
DEFAULT_ALLOWED = frozenset(ALLOWED_HOSTS)
ALLOWED_PORT = 443
LISTEN_PORT = 3128
MAX_HEADER_BYTES = 8192
MAX_TUNNELS = 128
SLOT_WAIT_S = 60  # a request waits this long for a free tunnel before it is refused as busy
HEADER_TIMEOUT_S = 10
CONNECT_TIMEOUT_S = 10  # per address tried
CONNECT_TRIES = 3
CONNECTS_IN_FLIGHT = 16
IDLE_TIMEOUT_S = 30  # no byte in either direction for this long ends a tunnel (npm keeps idle sockets open)
MAX_TUNNEL_S = 900  # a tunnel never outlives this, busy or not (the install itself is capped at 600 s)
CHUNK = 65536
MAX_HELLO_BYTES = 65536  # a ClientHello larger than this (several records) is refused
TLS_HANDSHAKE = 0x16
TLS_CLIENT_HELLO = 0x01
SNI_EXTENSION = 0x0000
SNI_HOST_NAME = 0x00
TUNNEL_REFUSED = -1  # _tunnel: the host resolved to no global address
TUNNEL_SNI = -2  # _tunnel: the ClientHello named another server, or none
_TARGET_RE = re.compile(r"^([A-Za-z0-9.-]{1,253}):([0-9]{1,5})$")


def refusal(method: str, target: str, allowed: frozenset[str] = DEFAULT_ALLOWED) -> str | None:
    """Why a request is refused, or None when it may be tunnelled."""
    if method != "CONNECT":
        return "method"
    m = _TARGET_RE.fullmatch(target)
    if m is None:
        return "target"
    host, port = m[1], int(m[2])
    if _is_ip(host):
        return "ip-literal"
    if host not in allowed:
        return "host"
    if port != ALLOWED_PORT:
        return "port"
    return None


def split_target(method: str, target: str) -> tuple[str, int]:
    """The host and port a request names, for the log (best effort; never used to connect)."""
    m = _TARGET_RE.fullmatch(target)
    if method == "CONNECT" and m is not None:
        return m[1], int(m[2])
    hostport = target.split("://", 1)[-1].split("/", 1)[0]
    host, _, port = hostport.rpartition(":")
    if host and port.isdigit():
        return host[:253], int(port)
    return hostport[:253], 80 if "://" in target else 0


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return bool(re.fullmatch(r"[0-9.]+", host))  # 2130706433, 127.1: what inet_aton still reads as an address
    return True


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def log(record: dict[str, object]) -> None:
    sys.stdout.write(json.dumps(record, separators=(",", ":")) + "\n")
    sys.stdout.flush()


class HeaderTimeoutError(TimeoutError):
    """The client sent no complete request head in time."""


class ConnectTimeoutError(TimeoutError):
    """The registry did not accept the upstream connection in time."""


async def _global_addresses(host: str, port: int) -> list[str]:
    """The host's global addresses, shuffled so tunnels spread over them; empty if it resolves only privately.

    IPv4 and IPv6 alternate (each family shuffled on its own), so the first CONNECT_TRIES always hold both families
    when the host has both. A plain shuffle could put three IPv6 addresses first, and on a host with no IPv6 route
    (a GitHub-hosted Ubuntu runner) every one of them fails: pypi.org has four of each, so ~1 connect in 14 failed."""
    infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    found = list(dict.fromkeys(str(i[4][0]) for i in infos if ipaddress.ip_address(str(i[4][0])).is_global))
    return _interleaved_families(found)


def _interleaved_families(addresses: list[str]) -> list[str]:
    v4 = [a for a in addresses if ipaddress.ip_address(a).version == 4]
    v6 = [a for a in addresses if ipaddress.ip_address(a).version == 6]
    random.shuffle(v4)
    random.shuffle(v6)
    families = [v4, v6]
    random.shuffle(families)  # neither family always first
    first, second = families
    out: list[str] = []
    for i in range(max(len(first), len(second))):
        out += first[i : i + 1] + second[i : i + 1]
    return out


async def _global_address(host: str, port: int) -> str | None:
    found = await _global_addresses(host, port)
    return found[0] if found else None


async def _connect(
    addresses: list[str], port: int, connecting: asyncio.Semaphore
) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    """Open the upstream connection, at most CONNECTS_IN_FLIGHT at a time, trying up to CONNECT_TRIES addresses.

    A real `npm ci` opens hundreds of tunnels in bursts; letting them all connect at once made connects time out on
    Docker Desktop (measured on real DepBench installs), while a bounded number in flight goes through. An address
    that times out, refuses, or cannot be reached (no IPv6 route, say) moves on to the next one."""
    async with connecting:
        for address in addresses[:CONNECT_TRIES]:
            try:
                return await asyncio.wait_for(asyncio.open_connection(address, port), CONNECT_TIMEOUT_S)
            except OSError:  # TimeoutError, ConnectionRefusedError, ENETUNREACH, ...
                continue
    raise ConnectTimeoutError


class Activity:
    """When a tunnel last moved a byte, in either direction: idle means both directions are silent.

    A download through CONNECT is one-way for its whole length (the client's TCP ACKs never reach the proxy), so a
    per-direction idle timeout cut any response that took longer than IDLE_TIMEOUT_S."""

    def __init__(self) -> None:
        self.last = asyncio.get_running_loop().time()

    def touch(self) -> None:
        self.last = asyncio.get_running_loop().time()

    def idle_for(self) -> float:
        return asyncio.get_running_loop().time() - self.last


async def _pipe(
    reader: asyncio.StreamReader, writer: asyncio.StreamWriter, counter: list[int], activity: Activity
) -> None:
    try:
        while True:
            wait = IDLE_TIMEOUT_S - activity.idle_for()
            if wait <= 0:
                break
            try:
                data = await asyncio.wait_for(reader.read(CHUNK), wait)
            except TimeoutError:
                continue  # this direction was quiet; the loop ends only if the other one was too
            if not data:
                break
            activity.touch()
            counter[0] += len(data)
            writer.write(data)
            await writer.drain()
    except OSError:
        pass
    finally:
        writer.close()


class _Cursor:
    def __init__(self, data: bytes) -> None:
        self.data, self.at = data, 0

    def take(self, n: int) -> bytes:
        if n < 0 or self.at + n > len(self.data):
            raise ValueError("truncated")
        chunk = self.data[self.at : self.at + n]
        self.at += n
        return chunk

    def num(self, n: int) -> int:
        return int.from_bytes(self.take(n), "big")

    def vector(self, len_bytes: int) -> bytes:
        return self.take(self.num(len_bytes))


def server_name(records: bytes) -> str | None:
    """The host name in the SNI extension of a TLS ClientHello (one or more handshake records), or None when the
    bytes are not a ClientHello or it names no host. Pure, so every shape is unit-tested."""
    try:
        cur, handshake = _Cursor(records), b""
        while cur.at < len(records):
            if cur.num(1) != TLS_HANDSHAKE:
                return None
            cur.take(2)  # record version
            handshake += cur.vector(2)
        hs = _Cursor(handshake)
        if hs.num(1) != TLS_CLIENT_HELLO:
            return None
        body = _Cursor(hs.take(hs.num(3)))
        body.take(2 + 32)  # client version, random
        body.vector(1)  # session id
        body.vector(2)  # cipher suites
        body.vector(1)  # compression methods
        extensions = _Cursor(body.vector(2))
        while extensions.at < len(extensions.data):
            kind, data = extensions.num(2), extensions.vector(2)
            if kind != SNI_EXTENSION:
                continue
            names = _Cursor(_Cursor(data).vector(2))
            while names.at < len(names.data):
                name_type, name = names.num(1), names.vector(2)
                if name_type == SNI_HOST_NAME:
                    return name.decode("ascii").lower().rstrip(".")
            return None
    except ValueError, UnicodeDecodeError:
        return None
    return None


async def _read_client_hello(reader: asyncio.StreamReader) -> bytes:
    """The client's handshake records up to the end of its first handshake message (the ClientHello), as read."""
    raw = b""
    need: int | None = None  # handshake bytes the ClientHello needs (4-byte header + its length), once known
    got = 0
    while need is None or got < need:
        header = await reader.readexactly(5)
        size = int.from_bytes(header[3:5], "big")
        if header[0] != TLS_HANDSHAKE or len(raw) + 5 + size > MAX_HELLO_BYTES:
            return raw + header  # not TLS, or too large: server_name() refuses it
        payload = await reader.readexactly(size)
        raw += header + payload
        if need is None and got + size >= 4:
            first = (raw[5:] if got == 0 else b"")[:4]
            if len(first) < 4:
                return raw  # a header split over records: refused (no client we serve does this)
            need = 4 + int.from_bytes(first[1:4], "big")
        got += size
    return raw


async def _tunnel(
    client_r: asyncio.StreamReader,
    client_w: asyncio.StreamWriter,
    host: str,
    port: int,
    connecting: asyncio.Semaphore,
) -> int:
    """Connect upstream, answer 200, check the ClientHello names `host`, copy both ways. Returns bytes moved;
    TUNNEL_REFUSED when upstream has no global address, TUNNEL_SNI when the ClientHello names another server."""
    addresses = await _global_addresses(host, port)
    if not addresses:
        return TUNNEL_REFUSED
    up_r, up_w = await _connect(addresses, port, connecting)
    up, down = [0], [0]
    try:
        client_w.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
        await client_w.drain()
        hello = await asyncio.wait_for(_read_client_hello(client_r), HEADER_TIMEOUT_S)
        if server_name(hello) != host:
            return TUNNEL_SNI
        up_w.write(hello)
        await up_w.drain()
        up[0] += len(hello)
        activity = Activity()
        pipes = asyncio.gather(_pipe(client_r, up_w, up, activity), _pipe(up_r, client_w, down, activity))
        with contextlib.suppress(TimeoutError):  # the overall cap: wait_for cancels both pipes, which close
            await asyncio.wait_for(pipes, MAX_TUNNEL_S)
    finally:
        up_w.close()
    return up[0] + down[0]


class Proxy:
    def __init__(self, allowed: frozenset[str] = DEFAULT_ALLOWED) -> None:
        self.allowed = allowed
        self.slots = asyncio.Semaphore(MAX_TUNNELS)
        self.connecting = asyncio.Semaphore(CONNECTS_IN_FLIGHT)

    async def _take_slot(self) -> bool:
        """Wait for a free tunnel slot; False when none frees up within SLOT_WAIT_S."""
        try:
            await asyncio.wait_for(self.slots.acquire(), SLOT_WAIT_S)
        except TimeoutError:
            return False
        return True

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        record: dict[str, object] = {"event": "request", "time": _now(), "host": "", "port": 0}
        record |= {"allowed": False, "bytes": 0}
        try:
            try:
                head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), HEADER_TIMEOUT_S)
            except TimeoutError as exc:
                raise HeaderTimeoutError from exc
            method, target = _request_line(head)
            record["host"], record["port"] = split_target(method, target)
            reason = refusal(method, target, self.allowed)
            if reason is None and not await self._take_slot():
                reason = "busy"
            if reason is not None:
                record["reason"] = reason
                writer.write(_status(405 if reason == "method" else 403))
                return
            try:
                # our host name (from the default set or our own argv), never the request text
                upstream = next(h for h in sorted(self.allowed) if h == str(record["host"]))
                moved = await _tunnel(reader, writer, upstream, ALLOWED_PORT, self.connecting)
            finally:
                self.slots.release()
            if moved == TUNNEL_SNI:  # the 200 is already sent: closing the tunnel is the refusal
                record["reason"] = "sni"
                return
            if moved < 0:
                record["reason"] = "upstream-address"
                writer.write(_status(403))
                return
            record["allowed"], record["bytes"] = True, moved
        except (TimeoutError, OSError, ValueError, asyncio.IncompleteReadError, asyncio.LimitOverrunError) as exc:
            record["reason"] = f"error:{type(exc).__name__}"
            writer.write(_status(400))
        finally:
            log(record)
            writer.close()


def _request_line(head: bytes) -> tuple[str, str]:
    parts = head.split(b"\r\n", 1)[0].decode("ascii").split(" ")
    if len(parts) != 3 or not parts[2].startswith("HTTP/1."):
        raise ValueError("bad request line")
    return parts[0], parts[1]


def _status(code: int) -> bytes:
    text = {400: "Bad Request", 403: "Forbidden", 405: "Method Not Allowed"}[code]
    return f"HTTP/1.1 {code} {text}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".encode()


async def main() -> None:
    proxy = Proxy(frozenset(sys.argv[1:]) or DEFAULT_ALLOWED)
    server = await asyncio.start_server(proxy.handle, "0.0.0.0", LISTEN_PORT, limit=MAX_HEADER_BYTES)  # noqa: S104
    log({"event": "ready", "time": _now(), "port": LISTEN_PORT})
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
