"""Limits on a transfer: a download stops past its expected size (a small gzip answer cannot fill the disk), every
transfer has a total deadline, the command hook gets a reduced environment, and the units allow the time."""

import gzip
import os
import re
import socket
import ssl
import sys
import threading
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from ddra.offhost import command, s3, transport
from ddra.offhost.command import CommandTransport
from ddra.offhost.transport import CopyError

from .test_s3_client import _client, _raw

ROOT = Path(__file__).resolve().parents[3]


def test_a_gzip_answer_is_refused_and_never_decompressed(tmp_path: Path) -> None:
    seen: list[httpx.Request] = []
    bomb = gzip.compress(b"\0" * (20 * 1024 * 1024))

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return _raw(200, bomb, {"content-encoding": "gzip"})

    out = tmp_path / "back"
    with pytest.raises(CopyError, match="content encoding"):
        _client(httpx.MockTransport(handle)).get("x.enc", out, max_bytes=1000)
    assert seen[0].headers["accept-encoding"] == "identity"
    assert not out.exists()


def test_a_download_over_max_bytes_stops_and_leaves_nothing(tmp_path: Path) -> None:
    big = _client(httpx.MockTransport(lambda r: _raw(200, b"x" * 5000)))
    out = tmp_path / "back"
    with pytest.raises(CopyError, match="larger than expected"):
        big.get("x.enc", out, max_bytes=4999)
    assert not out.exists()


class Slow(httpx.SyncByteStream):
    def __iter__(self) -> Iterator[bytes]:
        yield b"a"
        yield b"b"


def test_a_download_past_the_total_deadline_stops(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(s3, "TRANSFER_S", -1.0)
    slow = _client(httpx.MockTransport(lambda r: httpx.Response(200, stream=Slow())))
    with pytest.raises(CopyError, match="took over"):
        slow.get("x.enc", tmp_path / "back", max_bytes=100)
    assert not (tmp_path / "back").exists()


def test_an_upload_past_the_total_deadline_stops(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(s3, "TRANSFER_S", -1.0)

    def handle(request: httpx.Request) -> httpx.Response:
        request.read()
        return httpx.Response(200)

    src = tmp_path / "x.enc"
    src.write_bytes(b"sealed")
    with pytest.raises(CopyError, match="took over"):
        _client(httpx.MockTransport(handle)).put(src, "x.enc")


def test_the_command_hook_is_stopped_at_the_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(command, "TRANSFER_S", 0.3)
    assert command.run_tool([sys.executable, "-c", "import time; time.sleep(5)"]) == -1


def test_a_hook_download_over_max_bytes_is_refused(tmp_path: Path) -> None:
    remote = tmp_path / "remote"
    remote.mkdir()
    (remote / "x.enc").write_bytes(b"y" * 100)
    with pytest.raises(CopyError, match="larger than expected"):
        CommandTransport(("cp",), str(remote)).get("x.enc", tmp_path / "back", max_bytes=99)
    assert not (tmp_path / "back").exists()


def test_the_hook_gets_no_service_secrets_but_keeps_tool_credentials(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DDRA_DATABASE_URL", "postgresql://u:pw@h/db")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-x")
    monkeypatch.setenv("AWS_PROFILE", "backup")
    monkeypatch.setenv("RCLONE_CONFIG", "/etc/rclone.conf")
    dump = tmp_path / "env.txt"
    code = command.run_tool(
        [sys.executable, "-c", f"import os; open({str(dump)!r}, 'w').write(repr(dict(os.environ)))"]
    )
    assert code == 0
    seen = dump.read_text()
    assert "DDRA_DATABASE_URL" not in seen
    assert "sk-x" not in seen
    assert "'AWS_PROFILE': 'backup'" in seen
    assert "'RCLONE_CONFIG'" in seen
    assert "'PATH'" in seen
    assert set(command.tool_env(os.environ)) <= set(os.environ)


@pytest.mark.parametrize(
    "unit", ["deploy/linux/systemd/ddra-backup.service", "deploy/compose/systemd/ddra-compose-backup.service"]
)
def test_the_backup_units_allow_a_dump_and_two_full_transfers(unit: str) -> None:
    found = re.findall(r"^TimeoutStartSec=(\d+)$", (ROOT / unit).read_text(), re.MULTILINE)
    assert found, unit
    assert int(found[0]) >= 2 * transport.TRANSFER_S + 1800  # put + read-back, and room for pg_dump


def _tls_context(tmp: Path) -> ssl.SSLContext:
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1")])
    now = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=1))
        .sign(key, hashes.SHA256())
    )
    (tmp / "c.pem").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    (tmp / "k.pem").write_bytes(
        key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    )
    ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    ctx.load_cert_chain(tmp / "c.pem", tmp / "k.pem")
    return ctx


def _trickle_server(tls: ssl.SSLContext | None = None) -> tuple[int, threading.Event]:
    """A server that reads the request, then sends its answer's headers one byte every 0.3 s."""
    done = threading.Event()
    ls = socket.socket()
    ls.bind(("127.0.0.1", 0))
    ls.listen(1)

    def run() -> None:
        conn, _ = ls.accept()
        if tls is not None:
            try:
                conn = tls.wrap_socket(conn, server_side=True)
            except OSError:
                return
        conn.settimeout(10)
        try:
            conn.recv(65536)
            for byte in b"HTTP/1.1 200 OK\r\nX-Pad: " + b"a" * 100:
                if done.is_set():
                    break
                conn.sendall(bytes([byte]))
                time.sleep(0.3)
        except OSError:
            pass
        finally:
            conn.close()
            ls.close()

    threading.Thread(target=run, daemon=True).start()
    return ls.getsockname()[1], done


@pytest.mark.parametrize(("method", "tls"), [("get", False), ("put", False), ("get", True), ("put", True)])
def test_the_deadline_covers_an_answer_whose_headers_trickle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, method: str, tls: bool
) -> None:
    monkeypatch.setattr(s3, "TRANSFER_S", 1.0)
    port, done = _trickle_server(_tls_context(tmp_path) if tls else None)
    scheme = "https" if tls else "http"
    t = s3.S3Transport(
        f"{scheme}://127.0.0.1:{port}",
        "us-east-1",
        "b",
        "",
        "AK",
        "SK",
        client=lambda: httpx.Client(timeout=5.0, verify=False),  # noqa: S501 - a throwaway local test certificate
    )
    src = tmp_path / "x.enc"
    src.write_bytes(b"sealed")
    started = time.monotonic()
    try:

        def call() -> None:
            if method == "get":
                t.get("x.enc", tmp_path / "back", max_bytes=100)
            else:
                t.put(src, "x.enc")

        with pytest.raises(CopyError, match="took over 1 s"):
            call()
    finally:
        done.set()
    assert time.monotonic() - started < 4.0  # per-read limit 5 s: only the total deadline stops it this soon
    assert not (tmp_path / "back").exists()


def test_the_hook_environment_keep_list_is_pinned() -> None:
    assert set(command.KEEP) == {
        "PATH", "HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "TMPDIR", "XDG_CONFIG_HOME", "SSH_AUTH_SOCK",
        "HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "NO_PROXY", "no_proxy", "SSL_CERT_FILE",
        "CLOUDSDK_CONFIG",
    }  # fmt: skip
    assert set(command.KEEP_PREFIXES) == {"AWS_", "RCLONE_", "B2_", "AZURE_", "GOOGLE_APPLICATION_CREDENTIALS"}
    env = {"SSH_AUTH_SOCK": "/s", "https_proxy": "p", "AZURE_CLIENT_ID": "a", "DDRA_X": "x", "PGPASSWORD": "pw"}
    assert command.tool_env(env) == {"SSH_AUTH_SOCK": "/s", "https_proxy": "p", "AZURE_CLIENT_ID": "a"}
