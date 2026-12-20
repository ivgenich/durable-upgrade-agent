"""One off-host copy end to end against a folder: success is recorded, a failed upload or a read-back that
differs is recorded as a failure, fetch gives back the dump, and a changed copy is never restored."""

import json
from pathlib import Path

import pytest

from ddra.mac import backup
from ddra.mac.backup import BackupError
from ddra.offhost import copy, status
from ddra.offhost.config import CopyConfig
from ddra.offhost.envelope import EnvelopeError
from ddra.offhost.transport import CopyError

from .helpers import FolderDest, key_file

DUMP = "ddra-20261220T031500Z.dump"


def _setup(tmp: Path, **dest: bool) -> tuple[Path, Path, CopyConfig, FolderDest]:
    backups = tmp / "backups"
    backups.mkdir(mode=0o700)
    dump = backups / DUMP
    dump.write_bytes(b"PGDMP fake dump " * 100)
    remote = FolderDest(tmp / "remote", **dest)
    return backups, dump, CopyConfig(remote, key_file(tmp)), remote


def test_a_good_copy_is_read_back_and_recorded(tmp_path: Path) -> None:
    backups, dump, cfg, remote = _setup(tmp_path)
    done = copy.send(dump, cfg, backups, now=1_000_000.0)
    assert done.name == DUMP + ".enc"
    assert (remote.root / done.name).stat().st_size == done.size
    assert list((backups / ".offhost").iterdir()) == []  # work files deleted
    found = status.read(backups)
    assert found == status.Status(configured=True, last_ok_at=1_000_000.0, last_ok_name=done.name)
    raw = json.loads(status.path(backups).read_text())
    assert raw["last_ok"]["sha256"] == done.sha256
    assert status.path(backups).stat().st_mode & 0o777 == 0o644


def test_a_failed_upload_is_recorded_and_keeps_the_last_good_copy(tmp_path: Path) -> None:
    backups, dump, cfg, _ = _setup(tmp_path)
    copy.send(dump, cfg, backups, now=1_000_000.0)
    bad = CopyConfig(FolderDest(tmp_path / "remote", fail_put=True), cfg.key_file)
    with pytest.raises(CopyError):
        copy.send(dump, bad, backups, now=1_100_000.0)
    found = status.read(backups)
    assert found is not None
    assert found.last_ok_at == 1_000_000.0
    assert found.last_error_at == 1_100_000.0
    assert found.last_error is not None
    assert "exit 1" in found.last_error


def test_a_read_back_that_differs_is_a_failure(tmp_path: Path) -> None:
    backups, dump, cfg, _ = _setup(tmp_path, corrupt=True)
    with pytest.raises(CopyError, match="read-back differs"):
        copy.send(dump, cfg, backups)
    found = status.read(backups)
    assert found is not None
    assert found.last_ok_at is None
    assert list((backups / ".offhost").iterdir()) == []


def test_a_bad_key_file_is_recorded_too(tmp_path: Path) -> None:
    backups, dump, cfg, _ = _setup(tmp_path)
    cfg.key_file.chmod(0o644)
    with pytest.raises(EnvelopeError):
        copy.send(dump, cfg, backups)
    found = status.read(backups)
    assert found is not None
    assert found.last_error is not None
    assert "0600" in found.last_error


def test_fetch_gives_back_the_same_dump(tmp_path: Path) -> None:
    backups, dump, cfg, _ = _setup(tmp_path)
    copy.send(dump, cfg, backups)
    out = copy.fetch(cfg, DUMP + ".enc", tmp_path / "restore")
    assert out == tmp_path / "restore" / DUMP
    assert out.read_bytes() == dump.read_bytes()
    assert sorted(p.name for p in out.parent.iterdir()) == [DUMP]


def test_fetch_refuses_a_changed_copy_and_writes_no_dump(tmp_path: Path) -> None:
    backups, dump, cfg, remote = _setup(tmp_path)
    copy.send(dump, cfg, backups)
    stored = remote.root / (DUMP + ".enc")
    raw = bytearray(stored.read_bytes())
    raw[-30] ^= 0xFF
    stored.write_bytes(bytes(raw))
    with pytest.raises(EnvelopeError, match="integrity check"):
        copy.fetch(cfg, DUMP, tmp_path / "restore")
    assert list((tmp_path / "restore").iterdir()) == []


def test_fetch_refuses_an_older_copy_put_under_a_newer_name(tmp_path: Path) -> None:
    backups, dump, cfg, remote = _setup(tmp_path)
    copy.send(dump, cfg, backups)
    (remote.root / (DUMP + ".enc")).rename(remote.root / "ddra-20261221T031500Z.dump.enc")
    with pytest.raises(EnvelopeError, match="says it is"):
        copy.fetch(cfg, "ddra-20261221T031500Z.dump.enc", tmp_path / "restore")


def test_restore_refuses_an_encrypted_copy(tmp_path: Path) -> None:
    backups, dump, cfg, remote = _setup(tmp_path)
    copy.send(dump, cfg, backups)
    with pytest.raises(BackupError, match="ddra-offhost open"):
        backup.restore(remote.root / (DUMP + ".enc"), "postgresql://x@127.0.0.1:1/never")


def test_newest_dump_ignores_other_files(tmp_path: Path) -> None:
    (tmp_path / "ddra-20261219T031500Z.dump").write_bytes(b"a")
    (tmp_path / "ddra-20261220T031500Z.dump").write_bytes(b"b")
    (tmp_path / status.FILE).write_text("{}")
    assert copy.newest_dump(tmp_path) == tmp_path / "ddra-20261220T031500Z.dump"


def test_open_keeps_its_input_when_it_sits_in_the_out_folder(tmp_path: Path) -> None:
    backups, dump, cfg, remote = _setup(tmp_path)
    copy.send(dump, cfg, backups)
    restore = tmp_path / "restore"
    restore.mkdir()
    sealed = restore / (DUMP + ".enc.download")  # named like a killed fetch's leftover
    sealed.write_bytes((remote.root / (DUMP + ".enc")).read_bytes())
    out = copy.open_file(sealed, cfg.key_file, restore)
    assert out.read_bytes() == dump.read_bytes()
    assert sealed.exists()
