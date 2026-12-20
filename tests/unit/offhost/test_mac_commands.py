"""`ddra-mac backup` copies off the host when configured and says "not configured" otherwise; `ddra-offhost fetch`
and `open` give back a checked dump and refuse a changed one; `ddra-mac status` shows the copy's state."""

import io
from pathlib import Path

import pytest

from ddra.core.config import Settings
from ddra.mac import backup
from ddra.mac import cli as mac_cli
from ddra.offhost import cli as offhost_cli
from ddra.offhost import status

from .helpers import key_file, settings

DUMP = "ddra-20261220T031500Z.dump"


def _fake_backup(url: str, dest: Path, **_: object) -> Path:
    dest.mkdir(parents=True, exist_ok=True)
    made = dest / DUMP
    made.write_bytes(b"PGDMP fake dump")
    return made


def _run(argv: list[str], cfg: Settings, backups: Path) -> tuple[int, str]:
    out = io.StringIO()
    code = mac_cli.main(
        argv, settings=lambda: cfg, out=out, backups_dir=lambda: backups, launchctl=lambda _argv: (1, "")
    )
    return code, out.getvalue()


def _offhost(argv: list[str], cfg: Settings) -> tuple[int, str]:
    out = io.StringIO()
    return offhost_cli.main(argv, settings=lambda: cfg, out=out), out.getvalue()


def _hooked(tmp: Path) -> Settings:
    (tmp / "remote").mkdir()
    return settings(backup_copy_to=str(tmp / "remote"), backup_copy_command="cp", backup_copy_key_file=key_file(tmp))


def test_backup_without_a_copy_configured_warns_and_records_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(backup, "backup", _fake_backup)
    code, text = _run(["backup"], settings(), tmp_path / "b")
    assert code == 0
    assert f"off-host copy: warning, {status.NOT_CONFIGURED}" in text
    assert status.read(tmp_path / "b") == status.Status(configured=False)


def test_backup_with_the_command_hook_copies_and_reads_back(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(backup, "backup", _fake_backup)
    cfg = _hooked(tmp_path)
    code, text = _run(["backup"], cfg, tmp_path / "b")
    assert code == 0, text
    assert "read back and matched" in text
    assert (tmp_path / "remote" / (DUMP + ".enc")).exists()
    found = status.read(tmp_path / "b")
    assert found is not None
    assert found.last_ok_name == DUMP + ".enc"
    code, text = _run(["status"], cfg, tmp_path / "b")
    assert "off-host backup copy: ok, last good copy 0 h ago" in text


def test_backup_exits_1_when_the_copy_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(backup, "backup", _fake_backup)
    cfg = settings(
        backup_copy_to=str(tmp_path / "nowhere"), backup_copy_command="false", backup_copy_key_file=key_file(tmp_path)
    )
    code, text = _run(["backup"], cfg, tmp_path / "b")
    assert code == 1
    assert "off-host copy FAILED (command false): copy command false failed (exit 1)" in text


def test_fetch_and_open_give_back_the_dump_and_refuse_a_changed_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(backup, "backup", _fake_backup)
    cfg = _hooked(tmp_path)
    assert _run(["backup"], cfg, tmp_path / "b")[0] == 0
    code, text = _offhost(["fetch", DUMP + ".enc", "--out", str(tmp_path / "r1")], cfg)
    assert code == 0, text
    assert (tmp_path / "r1" / DUMP).read_bytes() == b"PGDMP fake dump"
    sealed = tmp_path / "remote" / (DUMP + ".enc")
    code, text = _offhost(["open", str(sealed), "--out", str(tmp_path / "r2")], cfg)
    assert code == 0, text
    raw = bytearray(sealed.read_bytes())
    raw[-1] ^= 1
    sealed.write_bytes(bytes(raw))
    code, text = _offhost(["open", str(sealed), "--out", str(tmp_path / "r3")], cfg)
    assert code == 1
    assert "open REFUSED: the copy failed its integrity check" in text
    assert list((tmp_path / "r3").iterdir()) == []
