"""Backups with pg_dump injected: file names, 14 kept, no password on argv or in errors; the notification argv."""

import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, BinaryIO

import pytest

from ddra.mac import backup, notify
from ddra.mac.backup import BackupError

URL = "postgresql://postgres:s3cr%40t@127.0.0.1:55432/ddra"


class PgDump:
    def __init__(self, rc: int = 0, err: str = "") -> None:
        self.rc, self.err = rc, err
        self.calls: list[tuple[list[str], dict[str, str]]] = []

    def __call__(self, argv: list[str], *, env: dict[str, str], stdin: BinaryIO | None, stdout: Any) -> tuple[int, str]:
        self.calls.append((argv, env))
        if self.rc == 0 and stdout is not None:
            stdout.write(b"PGDMP fake dump")
        return self.rc, self.err


def test_backup_names_the_file_by_utc_time_and_keeps_the_password_off_argv(tmp_path: Path) -> None:
    dump = PgDump()
    made = backup.backup(URL, tmp_path, now=datetime(2026, 12, 14, 3, 15, tzinfo=UTC), run=dump)
    assert made == tmp_path / "ddra-20261214T031500Z.dump"
    assert made.read_bytes() == b"PGDMP fake dump"
    assert made.stat().st_mode & 0o777 == 0o600
    argv, env = dump.calls[0]
    assert argv == ["pg_dump", "-Fc", "--dbname", "postgresql://postgres@127.0.0.1:55432/ddra"]
    assert "s3cr" not in " ".join(argv)
    assert env["PGPASSWORD"] == "s3cr@t"  # decoded from the URL's %40


def test_only_the_newest_14_are_kept(tmp_path: Path) -> None:
    start = datetime(2026, 11, 1, tzinfo=UTC)
    for day in range(20):
        backup.backup(URL, tmp_path, now=start + timedelta(days=day), run=PgDump())
    kept = sorted(p.name for p in tmp_path.glob("ddra-*.dump"))
    assert len(kept) == 14
    assert kept[0] == "ddra-20261107T000000Z.dump"


def test_a_failed_dump_leaves_no_file_and_masks_the_password(tmp_path: Path) -> None:
    with pytest.raises(BackupError) as info:
        backup.backup(URL, tmp_path, run=PgDump(1, 'FATAL: password "s3cr@t" authentication failed'))
    assert "s3cr" not in str(info.value)
    assert list(tmp_path.iterdir()) == []


def test_tools_inside_a_container_reach_the_database_on_its_own_port(tmp_path: Path) -> None:
    dump = PgDump()
    tools = backup.Tools(prefix=("docker", "exec", "-i", "-e", "PGPASSWORD", "pg"), host="127.0.0.1:5432")
    backup.backup(URL, tmp_path, tools=tools, run=dump)
    argv, _ = dump.calls[0]
    assert argv[:7] == ["docker", "exec", "-i", "-e", "PGPASSWORD", "pg", "pg_dump"]
    assert argv[-1] == "postgresql://postgres@127.0.0.1:5432/ddra"


def test_the_notification_text_is_an_argument_not_script_source() -> None:
    body = 'run "x" ended"; do shell script "rm -rf ~'
    argv = notify.argv_for(body, "ddra alert")
    assert argv[-2:] == [body, "ddra alert"]
    assert all(body not in a for a in argv[:-2])
    sent: list[list[str]] = []

    def run(argv: list[str]) -> int:
        sent.append(argv)
        return 0

    assert notify.notify("hello", run=run)
    assert sent[0][0] == "osascript"


def test_the_partial_dump_is_private_from_its_first_byte(tmp_path: Path) -> None:
    modes: list[int] = []

    def dump(argv: list[str], *, env: dict[str, str], stdin: BinaryIO | None, stdout: Any) -> tuple[int, str]:
        modes.append(os.fstat(stdout.fileno()).st_mode & 0o777)
        stdout.write(b"PGDMP")
        return 0, ""

    backup.backup(URL, tmp_path, run=dump)
    assert modes == [0o600]


def test_a_missing_pg_dump_leaves_no_partial_file(tmp_path: Path) -> None:
    def missing(argv: list[str], *, env: dict[str, str], stdin: BinaryIO | None, stdout: Any) -> tuple[int, str]:
        stdout.write(b"PG")
        raise FileNotFoundError("pg_dump")

    with pytest.raises(FileNotFoundError):
        backup.backup(URL, tmp_path, run=missing)
    assert list(tmp_path.iterdir()) == []


def test_the_tools_get_no_other_secret_from_the_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-not-for-pg")
    monkeypatch.setenv("DDRA_WEBHOOK_SECRET", "whsec")
    dump = PgDump()
    backup.backup(URL, tmp_path, run=dump)
    _, env = dump.calls[0]
    assert "ANTHROPIC_API_KEY" not in env
    assert "DDRA_WEBHOOK_SECRET" not in env
    assert "PATH" in env
