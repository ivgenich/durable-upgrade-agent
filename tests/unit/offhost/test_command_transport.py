"""The command hook: `<command> SOURCE DESTINATION` both ways, no shell, and no tool output in errors."""

from pathlib import Path

import pytest

from ddra.offhost import copy
from ddra.offhost.command import CommandTransport
from ddra.offhost.config import CopyConfig
from ddra.offhost.transport import CopyError

from .helpers import key_file


def _record(calls: list[list[str]], argv: list[str]) -> int:
    calls.append(argv)
    return 0


def test_copy_and_read_back_pass_source_then_destination(tmp_path: Path) -> None:
    calls: list[list[str]] = []
    t = CommandTransport(
        ("rclone", "copyto", "--s3-no-check-bucket"), "remote:bucket/ddra/", run=lambda a: _record(calls, a)
    )
    t.put(tmp_path / "x.enc", "x.enc")
    t.get("x.enc", tmp_path / "back", max_bytes=10)
    assert calls == [
        ["rclone", "copyto", "--s3-no-check-bucket", str(tmp_path / "x.enc"), "remote:bucket/ddra/x.enc"],
        ["rclone", "copyto", "--s3-no-check-bucket", "remote:bucket/ddra/x.enc", str(tmp_path / "back")],
    ]
    assert t.describe() == "command rclone"


def test_a_failing_tool_names_its_exit_code_only(tmp_path: Path) -> None:
    t = CommandTransport(("/usr/bin/scp", "-q"), "host:/b", run=lambda a: 7)
    with pytest.raises(CopyError, match=r"copy command scp failed \(exit 7\)"):
        t.put(tmp_path / "x.enc", "x.enc")


def test_a_real_tool_runs_without_a_shell(tmp_path: Path) -> None:
    src = tmp_path / "a; touch pwned"
    src.write_bytes(b"data")
    dest = tmp_path / "dest"
    dest.mkdir()
    CommandTransport(("cp",), str(dest)).put(src, "copy.enc")
    assert (dest / "copy.enc").read_bytes() == b"data"
    assert not (tmp_path / "pwned").exists()
    assert not Path("pwned").exists()


def test_a_failed_fetch_is_called_a_download_and_a_failed_read_back_a_read_back(tmp_path: Path) -> None:
    t = CommandTransport(("rclone", "copyto"), "remote:b", run=lambda a: 3)
    with pytest.raises(CopyError, match=r"^download command rclone failed \(exit 3\)"):
        t.get("x.enc", tmp_path / "got", max_bytes=10)
    with pytest.raises(CopyError, match=r"^read-back command rclone failed \(exit 3\)"):
        t.get("x.enc", tmp_path / "back", max_bytes=10, what="read-back")


def test_fetch_through_a_failing_tool_says_download(tmp_path: Path) -> None:
    cfg = CopyConfig(CommandTransport(("rclone", "copyto"), "remote:b", run=lambda a: 3), key_file(tmp_path))
    with pytest.raises(CopyError, match=r"^download command rclone failed"):
        copy.fetch(cfg, "ddra-20261220T031500Z.dump.enc", tmp_path / "restore")


def test_a_failed_read_back_after_a_copy_says_read_back(tmp_path: Path) -> None:
    codes = iter([0, 3])  # the upload works, the read-back fails
    cfg = CopyConfig(CommandTransport(("rclone", "copyto"), "remote:b", run=lambda a: next(codes)), key_file(tmp_path))
    dump = tmp_path / "ddra-20261220T031500Z.dump"
    dump.write_bytes(b"dump")
    backups = tmp_path / "backups"
    backups.mkdir()
    with pytest.raises(CopyError, match=r"^read-back command rclone failed \(exit 3\)"):
        copy.send(dump, cfg, backups)
