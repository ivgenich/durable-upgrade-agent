"""Smaller hardening: `open` checks the name a file was given, the S3 secret through a mounted file, key files that
are not regular files, leftovers of a killed run, plain-http and bad endpoints, a command that cannot be split,
and an unexpected error during a copy."""

import io
import os
import shutil
from pathlib import Path

import httpx
import pytest

from ddra.core import secret_files
from ddra.core.config import Settings
from ddra.mac import cli as mac_cli
from ddra.offhost import cli as offhost_cli
from ddra.offhost import config, copy, envelope, status
from ddra.offhost.config import CopyConfig
from ddra.offhost.envelope import EnvelopeError
from ddra.offhost.s3 import S3Transport, plain_http_warning
from ddra.offhost.transport import CopyError

from .helpers import FolderDest, key_file, settings

ROOT = Path(__file__).resolve().parents[3]
OLD, NEW = "ddra-20261219T031500Z.dump", "ddra-20261220T031500Z.dump"


def _copied(tmp: Path) -> tuple[CopyConfig, Path]:
    backups = tmp / "b"
    backups.mkdir()
    (backups / OLD).write_bytes(b"PGDMP old")
    cfg = CopyConfig(FolderDest(tmp / "remote"), key_file(tmp))
    copy.send(backups / OLD, cfg, backups)
    return cfg, tmp / "remote" / (OLD + ".enc")


def test_open_refuses_an_older_copy_renamed_to_a_newer_name(tmp_path: Path) -> None:
    cfg, sealed = _copied(tmp_path)
    renamed = tmp_path / (NEW + ".enc")
    shutil.copyfile(sealed, renamed)
    with pytest.raises(EnvelopeError, match="says it is"):
        copy.open_file(renamed, cfg.key_file, tmp_path / "out")
    other = tmp_path / "my-download.bin"  # a name we did not give: the copy's own name is used
    shutil.copyfile(sealed, other)
    assert copy.open_file(other, cfg.key_file, tmp_path / "out2").name == OLD


def test_the_s3_secret_can_come_from_a_file(tmp_path: Path) -> None:
    secret = tmp_path / "s3-secret"
    secret.write_text("sekret\n")
    env = {"DDRA_BACKUP_S3_SECRET_ACCESS_KEY_FILE": str(secret)}
    assert secret_files.load(env) == ["DDRA_BACKUP_S3_SECRET_ACCESS_KEY"]
    assert env["DDRA_BACKUP_S3_SECRET_ACCESS_KEY"] == "sekret"
    compose = (ROOT / "deploy/compose/compose.yaml").read_text()
    assert "DDRA_BACKUP_S3_SECRET_ACCESS_KEY_FILE: /run/backup-s3-secret" in compose
    example = (ROOT / "deploy/compose/env/backup-copy.env.example").read_text()
    assert "\nDDRA_BACKUP_S3_SECRET_ACCESS_KEY=" not in example


@pytest.mark.parametrize("kind", ["devnull", "dir", "fifo"])
def test_a_key_that_is_not_a_regular_file_is_refused(tmp_path: Path, kind: str) -> None:
    path = {"devnull": Path(os.devnull), "dir": tmp_path, "fifo": tmp_path / "fifo"}[kind]
    if kind == "fifo":
        os.mkfifo(path, 0o600)
    with pytest.raises(EnvelopeError):
        envelope.load_key(path)


def test_leftovers_of_a_killed_run_are_removed(tmp_path: Path) -> None:
    cfg, _ = _copied(tmp_path)
    work = tmp_path / "b" / ".offhost"
    (work / "x.dump.enc").write_bytes(b"old sealed copy")
    out = tmp_path / "out"
    out.mkdir()
    ours = (
        "ddra-20261218T031500Z.dump.enc.download",
        "ddra-20261218T031500Z.dump.enc.opening",
        "ddra-20261218T031500Z.dump.enc.opening.partial",
        ".ddra-open.opening.partial",
    )
    for name in ours:
        (out / name).write_bytes(b"half a dump")
    copy.send(tmp_path / "b" / OLD, cfg, tmp_path / "b")
    assert list(work.iterdir()) == []
    copy.fetch(cfg, OLD, out)
    assert sorted(p.name for p in out.iterdir()) == [OLD]


def test_cleanup_never_touches_the_users_own_files(tmp_path: Path) -> None:
    cfg, _ = _copied(tmp_path)
    out = tmp_path / "Downloads"
    out.mkdir()
    (out / "thesis.partial").write_bytes(b"my thesis")
    (out / "movie.mp4.download").mkdir()  # a Safari download is a folder
    (out / "notes.opening").write_bytes(b"mine")
    outside = tmp_path / "outside.txt"
    outside.write_bytes(b"keep me")
    (out / "ddra-20261218T031500Z.dump.enc.download").symlink_to(outside)
    copy.fetch(cfg, OLD, out)
    names = sorted(p.name for p in out.iterdir())
    assert names == sorted([OLD, "thesis.partial", "movie.mp4.download", "notes.opening"])
    assert outside.read_bytes() == b"keep me"  # the link went, not its target


def test_an_offhost_work_folder_that_is_a_link_is_refused(tmp_path: Path) -> None:
    backups = tmp_path / "b"
    backups.mkdir()
    (backups / OLD).write_bytes(b"PGDMP")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "precious").write_bytes(b"keep")
    (backups / ".offhost").symlink_to(elsewhere)
    cfg = CopyConfig(FolderDest(tmp_path / "remote"), key_file(tmp_path))
    with pytest.raises(CopyError, match="not a plain folder"):
        copy.send(backups / OLD, cfg, backups)
    assert (elsewhere / "precious").read_bytes() == b"keep"


def test_fetch_and_open_report_a_local_file_error_without_a_traceback(tmp_path: Path) -> None:
    cfg, sealed = _copied(tmp_path)
    blocked = tmp_path / "blocked"
    blocked.mkdir(mode=0o500)
    hooked = settings(
        backup_copy_to=str(tmp_path / "remote"), backup_copy_command="cp", backup_copy_key_file=cfg.key_file
    )
    try:
        for argv, word in (
            (["fetch", OLD + ".enc", "--out", str(blocked / "sub")], "fetch"),
            (["open", str(sealed), "--out", str(blocked / "sub")], "open"),
        ):
            out = io.StringIO()
            assert offhost_cli.main(argv, settings=lambda: hooked, out=out) == 1
            assert out.getvalue() == f"{word} FAILED: local file error (PermissionError)\n"
    finally:
        blocked.chmod(0o700)


def test_a_nested_record_does_not_block_the_next_write(tmp_path: Path) -> None:
    status.path(tmp_path).write_text("[" * 100_000 + "]" * 100_000)
    status.record_ok(tmp_path, name="a.enc", size=1, sha256="x", now=1_000_000.0)
    found = status.read(tmp_path)
    assert found is not None
    assert found.last_ok_at == 1_000_000.0


def test_plain_http_to_another_machine_is_a_warning() -> None:
    assert plain_http_warning("http://127.0.0.1:9000") is None
    assert plain_http_warning("http://localhost:9000") is None
    assert plain_http_warning("https://s3.example.com") is None
    assert plain_http_warning("http://nas.lan:9000") is not None
    cfg = config.from_settings(
        settings(
            backup_copy_to="s3://b",
            backup_copy_key_file=Path("/k"),
            backup_s3_endpoint="http://nas.lan:9000",
            backup_s3_access_key_id="a",
            backup_s3_secret_access_key="s",
        )
    )
    assert cfg is not None
    assert cfg.warning is not None


def test_a_bad_endpoint_is_a_clear_copy_error(tmp_path: Path) -> None:
    src = tmp_path / "x.enc"
    src.write_bytes(b"x")
    with pytest.raises(CopyError, match="not a valid URL"):
        S3Transport("http://host:99999", "r", "b", "", "a", "s")._target("x.enc")
    for endpoint in ("http://exa\x7fmple", "http://xn--", "http://bad host"):  # InvalidURL, IDNA, no such host
        t = S3Transport(endpoint, "r", "b", "", "a", "s", client=lambda: httpx.Client())
        with pytest.raises(CopyError):
            t.put(src, "x.enc")
        with pytest.raises(CopyError):
            t.get("x.enc", tmp_path / "back", max_bytes=10)


def test_a_command_with_an_unbalanced_quote_is_a_clear_error() -> None:
    with pytest.raises(CopyError, match="unbalanced quote"):
        config.from_settings(
            settings(backup_copy_to="nas:/b", backup_copy_command="scp 'oops", backup_copy_key_file=Path("/k"))
        )


def test_an_unexpected_error_is_reported_keeps_the_dump_and_exits_1(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*_a: object, **_k: object) -> None:
        raise RuntimeError("secret detail")

    monkeypatch.setattr(copy, "_send", boom)
    dump = tmp_path / NEW
    dump.write_bytes(b"PGDMP")
    cfg = settings(backup_copy_to=str(tmp_path), backup_copy_command="cp", backup_copy_key_file=key_file(tmp_path))
    out = io.StringIO()
    assert offhost_cli.copy_after_backup(dump, cfg, tmp_path, out.write) == 1
    assert out.getvalue() == "off-host copy FAILED (command cp): unexpected error (RuntimeError)\n"
    assert dump.exists()
    found = status.read(tmp_path)
    assert found is not None
    assert found.last_error == "unexpected error (RuntimeError)"


def test_ddra_mac_status_survives_settings_that_do_not_load(tmp_path: Path) -> None:
    def broken() -> Settings:
        raise ValueError("bad setting")

    out = io.StringIO()
    code = mac_cli.main(
        ["status"], settings=broken, out=out, backups_dir=lambda: tmp_path, launchctl=lambda _argv: (1, "")
    )
    assert code == 0
    assert "off-host backup copy: unknown (ValueError)" in out.getvalue()
