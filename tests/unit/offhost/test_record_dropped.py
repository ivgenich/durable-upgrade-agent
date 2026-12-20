"""A record the service cannot read is an alert, not "not configured"; a copy that was configured and is not any
more (DDRA_BACKUP_COPY_TO unset, backup-copy.env missing) is its own warning. Either way the stale-copy alert
cannot turn itself off without a word."""

import io
import os
from pathlib import Path

import pytest

from ddra.alert import host_checks
from ddra.app.metrics_text import render
from ddra.core.config import Settings
from ddra.offhost import cli, status

NOW = 2_000_000_000.0


@pytest.mark.parametrize("raw", ["not json", "[]", '"configured"', "null", "{"])
def test_a_malformed_record_is_an_alert_not_not_configured(tmp_path: Path, raw: str) -> None:
    status.path(tmp_path).write_text(raw)
    found = status.safe_alert(tmp_path, 36)
    assert found is not None
    assert found.key == "offhost:unreadable"
    assert status.safe_warning(tmp_path) == status.UNREADABLE
    assert status.safe_health_fields(tmp_path, 36)["offhost_backup"] == status.UNREADABLE
    env = {"DDRA_BACKUP_DIR": str(tmp_path)}
    (tmp_path / "ddra-1.dump").write_bytes(b"x")
    assert [a.key for a in host_checks.check(env)] == ["offhost:unreadable"]


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads any file")
def test_a_record_that_cannot_be_read_is_an_alert(tmp_path: Path) -> None:
    status.record_ok(tmp_path, name="a.enc", size=1, sha256="ab", now=NOW)
    status.path(tmp_path).chmod(0)
    found = status.safe_alert(tmp_path, 36)
    assert found is not None
    assert found.key == "offhost:unreadable"
    assert "PermissionError" in found.text


def _backup_without_copy(where: Path) -> str:
    out = io.StringIO()
    dump = where / "ddra-1.dump"
    dump.write_bytes(b"x")
    cfg = Settings(_env_file=None, backup_copy_to="")  # type: ignore[call-arg]
    assert cli.copy_after_backup(dump, cfg, where, out.write) == 0
    return out.getvalue()


def test_a_copy_configured_before_and_missing_now_is_a_warning(tmp_path: Path) -> None:
    status.record_ok(tmp_path, name="a.enc", size=1, sha256="ab", now=NOW)
    text = _backup_without_copy(tmp_path)  # backup-copy.env went missing
    warning = status.dropped(tmp_path)
    assert warning.startswith(status.DROPPED)
    assert warning.endswith(f"delete {tmp_path / 'offhost-copy.json'}")  # the full path of the record
    assert text == f"off-host copy: warning, {warning}\n"
    assert status.safe_warning(tmp_path) == warning
    assert status.safe_health_fields(tmp_path, 36)["warnings"] == [f"offhost_backup: {warning}"]
    assert host_checks.warnings({"DDRA_BACKUP_DIR": str(tmp_path)}) == [warning]
    _backup_without_copy(tmp_path)  # it stays until the record is deleted or a copy runs again
    assert status.safe_warning(tmp_path) == warning
    status.record_ok(tmp_path, name="b.enc", size=1, sha256="cd", now=NOW + 1)
    assert status.safe_warning(tmp_path) is None


def test_an_unreadable_record_keeps_the_configured_gauge(tmp_path: Path) -> None:
    status.path(tmp_path).write_text("not json")
    text = render(status.safe_metrics(tmp_path))
    assert "ddra_backup_offhost_configured 1" in text
    assert "ddra_backup_offhost_record_unreadable 1" in text
    status.record_ok(tmp_path, name="a.enc", size=1, sha256="ab", now=NOW)
    assert "ddra_backup_offhost_record_unreadable 0" in render(status.safe_metrics(tmp_path))


def test_never_configured_stays_the_plain_warning(tmp_path: Path) -> None:
    assert _backup_without_copy(tmp_path) == f"off-host copy: warning, {status.NOT_CONFIGURED}\n"
    assert status.safe_warning(tmp_path) == status.NOT_CONFIGURED
