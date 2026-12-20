"""The off-host copy's record, `offhost-copy.json` in the backups folder, and what the alert jobs, /healthz and
/metrics make of it.

Each `ddra-mac backup` (and `ddra-offhost copy`) writes it: whether a copy is configured, the last good copy (when,
which dump, its size and SHA-256) and the last failure (when, a short fixed reason). Mode 0644: it holds no secret,
and the service, running as another user in the compose stack, reads it.

- not configured: a warning (printed by the alert jobs, in /healthz `warnings`, ddra_backup_offhost_configured 0),
  never sent as an alert: copying off the host is the operator's choice. A record that was configured before and
  is not now (the setting or backup-copy.env went missing) gets its own warning, `dropped`.
- a record that is there but cannot be read or is malformed: an alert ("record unreadable"), never "not
  configured", so a broken record cannot turn the stale-copy alert off.
- configured, and no good copy yet or the last one older than DDRA_BACKUP_COPY_MAX_AGE_H (36): an alert.
"""

import json
import math
import os
import time
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ddra.app.metrics_text import Metric, gauge
from ddra.mac import paths
from ddra.mac.alerts import Alert

FILE = "offhost-copy.json"
MAX_AGE_H = 36.0
UNREADABLE = "off-host copy record unreadable"
MAX_TS = 4_102_444_800.0  # 2100-01-01: a larger time is not one we wrote
CLOCK_SKEW_S = 300.0
NOT_CONFIGURED = "no off-host copy configured (DDRA_BACKUP_COPY_TO)"
DROPPED = "off-host copies were configured before and are not now"  # the start of `dropped`'s text


def dropped(backup_dir: Path | None) -> str:
    """The warning when copies were configured before and are not now, naming the record to delete."""
    where = path(backup_dir) if backup_dir is not None else FILE
    return (
        f"{DROPPED}: DDRA_BACKUP_COPY_TO is unset (a missing backup-copy.env?). If that is on purpose, delete {where}"
    )


@dataclass(frozen=True)
class Status:
    configured: bool
    last_ok_at: float | None = None
    last_ok_name: str | None = None
    last_error_at: float | None = None
    last_error: str | None = None
    was_configured: bool = False  # not configured now, but a backup ran with a copy configured before


def backup_dir_from(env: Mapping[str, str]) -> Path:
    """DDRA_BACKUP_DIR (the compose stack and the Linux alert unit set it), else the Mac layout's backups folder."""
    found = env.get("DDRA_BACKUP_DIR", "").strip()
    return Path(found) if found else paths.backups_dir()


def path(backup_dir: Path) -> Path:
    return backup_dir / FILE


class UnreadableError(Exception):
    """The record is there but cannot be read, or is not a JSON object: an alert, never "not configured"."""


def read(backup_dir: Path) -> Status | None:
    """None when there is no record (no backup has run since the copy was added). Raises UnreadableError when it
    cannot be read or is malformed: a broken record must not turn the stale-copy alert off."""
    try:
        raw: dict[str, Any] = json.loads(path(backup_dir).read_text())
    except FileNotFoundError:
        return None
    except (OSError, ValueError, RecursionError) as exc:  # RecursionError: deeply nested JSON
        raise UnreadableError(type(exc).__name__) from exc
    if not isinstance(raw, dict):
        raise UnreadableError(f"a JSON {type(raw).__name__}, not an object")
    ok = _part(raw, "last_ok")
    err = _part(raw, "last_error")
    return Status(
        configured=raw.get("configured") is True,
        was_configured=raw.get("was_configured") is True,
        last_ok_at=_num(ok.get("at_ts")),
        last_ok_name=ok["name"][:200] if isinstance(ok.get("name"), str) else None,
        last_error_at=_num(err.get("at_ts")),
        last_error=err["what"][:200] if isinstance(err.get("what"), str) else None,
    )


def _part(raw: dict[str, Any], name: str) -> dict[str, Any]:
    found = raw.get(name)
    return found if isinstance(found, dict) else {}


def _num(v: object) -> float | None:
    """A Unix time we could have written: a finite int or float (not a bool) between 0 and 2100."""
    if isinstance(v, bool) or not isinstance(v, int | float):
        return None
    try:
        f = float(v)
    except OverflowError:
        return None
    return f if math.isfinite(f) and 0 < f < MAX_TS else None


def _stamp(ts: float) -> str:
    return datetime.fromtimestamp(ts, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _write(backup_dir: Path, raw: dict[str, Any]) -> None:
    backup_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = path(backup_dir).with_suffix(".json.tmp")
    tmp.unlink(missing_ok=True)
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644), "w") as f:
        f.write(json.dumps(raw, indent=1, sort_keys=True) + "\n")
    tmp.rename(path(backup_dir))


def _current(backup_dir: Path) -> dict[str, Any]:
    try:
        raw = json.loads(path(backup_dir).read_text())
    except OSError, ValueError, RecursionError:  # a broken record must not block the next write
        return {}
    return raw if isinstance(raw, dict) else {}


def _configured_again(backup_dir: Path) -> dict[str, Any]:
    return {k: v for k, v in _current(backup_dir).items() if k != "was_configured"}


def record_off(backup_dir: Path) -> bool:
    """Record "not configured". True when copies were configured before (the setting or its env file went
    missing?): that stays in the record, as a warning, until the record is deleted."""
    now = _current(backup_dir)
    dropped = now.get("configured") is True or now.get("was_configured") is True
    _write(backup_dir, {**now, "configured": False, **({"was_configured": True} if dropped else {})})
    return dropped


def record_ok(backup_dir: Path, *, name: str, size: int, sha256: str, now: float | None = None) -> None:
    ts = time.time() if now is None else now
    ok = {"at": _stamp(ts), "at_ts": ts, "name": name, "bytes": size, "sha256": sha256}
    _write(backup_dir, {**_configured_again(backup_dir), "configured": True, "last_ok": ok})


def record_error(backup_dir: Path, what: str, *, now: float | None = None) -> None:
    ts = time.time() if now is None else now
    err = {"at": _stamp(ts), "at_ts": ts, "what": what[:200]}
    _write(backup_dir, {**_configured_again(backup_dir), "configured": True, "last_error": err})


def warning(s: Status | None, backup_dir: Path | None = None) -> str | None:
    """The one warning (not an alert): no copy configured, or no longer configured (`dropped`)."""
    if s is not None and not s.configured and s.was_configured:
        return dropped(backup_dir)
    return NOT_CONFIGURED if s is None or not s.configured else None


def alert(s: Status | None, max_age_h: float = MAX_AGE_H, *, now: float | None = None) -> Alert | None:
    if s is None or not s.configured:
        return None
    now = time.time() if now is None else now
    why = f" Last failure: {s.last_error}." if s.last_error and (s.last_error_at or 0) >= (s.last_ok_at or 0) else ""
    if s.last_ok_at is None:
        return Alert("offhost:none", f"ddra: no off-host backup copy has been made yet.{why}")
    if s.last_ok_at > now + CLOCK_SKEW_S:  # a clock jump or an edited record must not hide a stale copy forever
        return Alert(
            "offhost:future", "ddra: the last good off-host backup copy is dated in the future: check the clock."
        )
    age_h = (now - s.last_ok_at) / 3600
    if age_h <= max_age_h:
        return None
    day = datetime.fromtimestamp(s.last_ok_at, UTC).date().isoformat()
    return Alert(
        f"offhost:{day}", f"ddra: last good off-host backup copy is {age_h:.0f} h old (limit {max_age_h:.0f} h).{why}"
    )


def health(
    s: Status | None, max_age_h: float = MAX_AGE_H, *, now: float | None = None, backup_dir: Path | None = None
) -> str:
    """One short line for /healthz and `ddra-mac status`."""
    if (w := warning(s, backup_dir)) is not None:
        return w
    assert s is not None
    found = alert(s, max_age_h, now=now)
    if found is not None:
        return found.text.removeprefix("ddra: ").split(" Last failure")[0].rstrip(".")
    assert s.last_ok_at is not None
    age_h = max(0.0, (time.time() if now is None else now) - s.last_ok_at) / 3600
    return f"ok, last good copy {age_h:.0f} h ago"


def recent_failure(s: Status | None) -> str | None:
    """The last attempt's failure, when it came after the last good copy (shown before the copy is stale)."""
    if s is None or not s.configured or s.last_error is None or s.last_error_at is None:
        return None
    return s.last_error if s.last_error_at > (s.last_ok_at or 0) else None


def health_fields(
    s: Status | None, max_age_h: float = MAX_AGE_H, *, now: float | None = None, backup_dir: Path | None = None
) -> dict[str, object]:
    """Added to the /healthz body. Never a failing check: a stale copy does not stop the service from working, and
    ddra-alert sends its own alert for it. "warnings" lists what to look at."""
    line = health(s, max_age_h, now=now, backup_dir=backup_dir)
    warnings = [] if line.startswith("ok") else [f"offhost_backup: {line}"]
    if line.startswith("ok") and (failed := recent_failure(s)) is not None:
        warnings.append(f"offhost_backup: last attempt failed: {failed}")
    return {"offhost_backup": line, "warnings": warnings}


# The callers below run inside /healthz, /metrics and the alert passes: a record that breaks the code above must
# never break those. Each answers "record unreadable" instead.


def safe_health_fields(backup_dir: Path, max_age_h: float) -> dict[str, object]:
    try:
        return health_fields(read(backup_dir), max_age_h, backup_dir=backup_dir)
    except Exception:
        return {"offhost_backup": UNREADABLE, "warnings": [f"offhost_backup: {UNREADABLE}"]}


def safe_metrics(backup_dir: Path) -> list[Metric]:
    """An unreadable record keeps ddra_backup_offhost_configured, at 1 (a record is there, so copies were set up),
    and sets ddra_backup_offhost_record_unreadable to 1; the last-good time is left out."""
    try:
        return metrics(read(backup_dir))
    except Exception:
        return _configured_gauge(1) + _unreadable_gauge(1)


def safe_alert(backup_dir: Path, max_age_h: float) -> Alert | None:
    try:
        return alert(read(backup_dir), max_age_h)
    except UnreadableError as exc:
        return Alert("offhost:unreadable", f"ddra: {UNREADABLE} ({exc}) in {backup_dir}")
    except Exception as exc:
        return Alert("offhost:unreadable", f"ddra: {UNREADABLE} ({type(exc).__name__}) in {backup_dir}")


def safe_warning(backup_dir: Path) -> str | None:
    try:
        return warning(read(backup_dir), backup_dir)
    except Exception:
        return UNREADABLE


def _configured_gauge(value: int) -> list[Metric]:
    return [
        gauge(
            "ddra_backup_offhost_configured",
            "1 when the last backup ran with an off-host copy configured (DDRA_BACKUP_COPY_TO), or the record is "
            "unreadable.",
            value,
        )
    ]


def _unreadable_gauge(value: int) -> list[Metric]:
    return [
        gauge(
            "ddra_backup_offhost_record_unreadable",
            "1 when offhost-copy.json is there but cannot be read or is malformed (an alert is sent).",
            value,
        )
    ]


def metrics(s: Status | None) -> list[Metric]:
    return [
        *_configured_gauge(1 if s is not None and s.configured else 0),
        *_unreadable_gauge(0),
        gauge(
            "ddra_backup_offhost_last_ok_timestamp_seconds",
            "Unix time of the last off-host copy that was read back and matched (absent when none).",
            None if s is None else s.last_ok_at,
        ),
    ]
