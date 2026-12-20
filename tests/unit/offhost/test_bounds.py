"""Limits on a transfer: a download stops past its expected size (a small gzip answer cannot fill the disk), every
transfer has a total deadline, the command hook gets a reduced environment, and the units allow the time."""

import gzip
import os
import re
import sys
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest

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
