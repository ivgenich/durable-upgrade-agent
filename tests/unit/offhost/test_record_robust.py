"""A broken or edited offhost-copy.json never breaks /healthz, /metrics or an alert pass; odd times are refused;
a future time and a recent failure are shown."""

import json
from pathlib import Path

import pytest

from ddra.alert import host_checks
from ddra.offhost import status
from ddra.offhost.status import Status

NOW = 2_000_000_000.0


def _write(tmp: Path, raw: object) -> None:
    status.path(tmp).write_text(json.dumps(raw))


@pytest.mark.parametrize("ts", [float("nan"), float("inf"), -1e300, 1e300, True, -5, 0, "1700000000", 10**400])
def test_odd_times_count_as_no_copy(tmp_path: Path, ts: object) -> None:
    text = json.dumps({"configured": True, "last_ok": {"at_ts": 0}}).replace("0}", "%s}")
    status.path(tmp_path).write_text(text % (json.dumps(ts) if not isinstance(ts, int) or ts is True else str(ts)))
    found = status.read(tmp_path)
    assert found is not None
    assert found.last_ok_at is None
    alert = status.alert(found, now=NOW)
    assert alert is not None
    assert alert.key == "offhost:none"
    assert status.safe_health_fields(tmp_path, 36)["offhost_backup"] == "no off-host backup copy has been made yet"


def test_deep_nesting_is_an_unreadable_record_and_odd_types_are_dropped(tmp_path: Path) -> None:
    status.path(tmp_path).write_text("[" * 100_000 + "]" * 100_000)
    with pytest.raises(status.UnreadableError):
        status.read(tmp_path)
    found_alert = status.safe_alert(tmp_path, 36)
    assert found_alert is not None
    assert found_alert.key == "offhost:unreadable"
    _write(tmp_path, {"configured": True, "last_ok": {"at_ts": NOW, "name": ["x"]}, "last_error": {"what": {"a": 1}}})
    found = status.read(tmp_path)
    assert found == Status(configured=True, last_ok_at=NOW)


def test_any_error_inside_is_record_unreadable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*_a: object, **_k: object) -> None:
        raise TypeError("boom")

    monkeypatch.setattr(status, "alert", broken)
    monkeypatch.setattr(status, "health_fields", broken)
    monkeypatch.setattr(status, "metrics", broken)
    monkeypatch.setattr(status, "warning", broken)
    assert status.safe_health_fields(tmp_path, 36) == {
        "offhost_backup": status.UNREADABLE,
        "warnings": [f"offhost_backup: {status.UNREADABLE}"],
    }
    shown = {m.name: [x.value for x in m.samples] for m in status.safe_metrics(tmp_path)}
    assert shown == {"ddra_backup_offhost_configured": [1], "ddra_backup_offhost_record_unreadable": [1]}
    found = status.safe_alert(tmp_path, 36)
    assert found is not None
    assert found.key == "offhost:unreadable"
    assert status.safe_warning(tmp_path) == status.UNREADABLE
    env = {"DDRA_BACKUP_DIR": str(tmp_path)}
    (tmp_path / "ddra-1.dump").write_bytes(b"x")
    assert [a.key for a in host_checks.check(env)] == ["offhost:unreadable"]
    assert host_checks.warnings(env) == [status.UNREADABLE]


def test_a_future_time_is_an_alert_not_a_fresh_copy() -> None:
    found = status.alert(Status(configured=True, last_ok_at=NOW + 3 * 86400), now=NOW)
    assert found is not None
    assert found.key == "offhost:future"
    assert status.alert(Status(configured=True, last_ok_at=NOW + 60), now=NOW) is None  # small clock skew


def test_a_recent_failure_is_a_warning_before_the_copy_is_stale() -> None:
    s = Status(configured=True, last_ok_at=NOW - 3600, last_error_at=NOW - 60, last_error="S3 upload answered HTTP 403")
    fields = status.health_fields(s, now=NOW)
    assert fields["offhost_backup"] == "ok, last good copy 1 h ago"
    assert fields["warnings"] == ["offhost_backup: last attempt failed: S3 upload answered HTTP 403"]
    older = Status(configured=True, last_ok_at=NOW - 60, last_error_at=NOW - 3600, last_error="old")
    assert status.health_fields(older, now=NOW)["warnings"] == []
