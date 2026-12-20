"""The record and what is made of it: a stale or missing copy is an alert, no copy configured is a warning only."""

from pathlib import Path

from ddra.offhost import status
from ddra.offhost.status import Status

H = 3600.0
NOW = 2_000_000.0


def test_no_copy_configured_is_a_warning_not_an_alert() -> None:
    for found in (None, Status(configured=False)):
        assert status.alert(found, now=NOW) is None
        assert status.warning(found) == status.NOT_CONFIGURED
        assert status.health_fields(found, now=NOW) == {
            "offhost_backup": status.NOT_CONFIGURED,
            "warnings": [f"offhost_backup: {status.NOT_CONFIGURED}"],
        }


def test_a_copy_older_than_the_limit_is_an_alert() -> None:
    stale = Status(configured=True, last_ok_at=NOW - 37 * H)
    found = status.alert(stale, 36, now=NOW)
    assert found is not None
    assert found.text == "ddra: last good off-host backup copy is 37 h old (limit 36 h)."
    assert status.alert(Status(configured=True, last_ok_at=NOW - 35 * H), 36, now=NOW) is None
    assert status.health(Status(configured=True, last_ok_at=NOW - 5 * H), now=NOW) == "ok, last good copy 5 h ago"


def test_configured_without_a_good_copy_is_an_alert_with_the_last_failure() -> None:
    found = status.alert(Status(configured=True, last_error_at=NOW, last_error="S3 upload answered HTTP 403"), now=NOW)
    assert found is not None
    assert found.key == "offhost:none"
    assert "HTTP 403" in found.text


def test_the_record_round_trips_and_survives_a_broken_file(tmp_path: Path) -> None:
    status.record_off(tmp_path)
    assert status.read(tmp_path) == Status(configured=False)
    status.record_ok(tmp_path, name="a.enc", size=3, sha256="ab", now=NOW)
    status.record_error(tmp_path, "boom", now=NOW + 1)
    assert status.read(tmp_path) == Status(True, NOW, "a.enc", NOW + 1, "boom")
    status.path(tmp_path).unlink()
    assert status.read(tmp_path) is None  # no record: no backup ran since the copy was added


def test_metrics_show_configured_and_the_last_good_time() -> None:
    names = {m.name: m for m in status.metrics(Status(configured=True, last_ok_at=NOW))}
    assert set(names) == {
        "ddra_backup_offhost_configured",
        "ddra_backup_offhost_last_ok_timestamp_seconds",
        "ddra_backup_offhost_record_unreadable",
    }
