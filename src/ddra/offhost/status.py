"""The off-host copy's record, `offhost-copy.json` in the backups folder, and what the alert jobs, /healthz and
/metrics make of it.

Each `ddra-mac backup` (and `ddra-offhost copy`) writes it: whether a copy is configured, the last good copy (when,
which dump, its size and SHA-256) and the last failure (when, a short fixed reason). Mode 0644: it holds no secret,
and the service, running as another user in the compose stack, reads it.

- not configured: a warning (printed by the alert jobs, in /healthz `warnings`, ddra_backup_offhost_configured 0),
  never sent as an alert: copying off the host is the operator's choice.
- configured, and no good copy yet or the last one older than DDRA_BACKUP_COPY_MAX_AGE_H (36): an alert.
"""

import json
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
NOT_CONFIGURED = "no off-host copy configured (DDRA_BACKUP_COPY_TO)"


@dataclass(frozen=True)
class Status:
    configured: bool
    last_ok_at: float | None = None
    last_ok_name: str | None = None
    last_error_at: float | None = None
    last_error: str | None = None


def backup_dir_from(env: Mapping[str, str]) -> Path:
    """DDRA_BACKUP_DIR (the compose stack and the Linux alert unit set it), else the Mac layout's backups folder."""
    found = env.get("DDRA_BACKUP_DIR", "").strip()
    return Path(found) if found else paths.backups_dir()


def path(backup_dir: Path) -> Path:
    return backup_dir / FILE


def read(backup_dir: Path) -> Status | None:
    """None when there is no record (no backup has run since the copy was added) or it cannot be read."""
    try:
        raw: dict[str, Any] = json.loads(path(backup_dir).read_text())
    except OSError, ValueError:
        return None
    if not isinstance(raw, dict):
        return None
    ok = _part(raw, "last_ok")
    err = _part(raw, "last_error")
    return Status(
        configured=raw.get("configured") is True,
        last_ok_at=_num(ok.get("at_ts")),
        last_ok_name=str(ok["name"]) if "name" in ok else None,
        last_error_at=_num(err.get("at_ts")),
        last_error=str(err["what"])[:200] if "what" in err else None,
    )


def _part(raw: dict[str, Any], name: str) -> dict[str, Any]:
    found = raw.get(name)
    return found if isinstance(found, dict) else {}


def _num(v: object) -> float | None:
    return float(v) if isinstance(v, int | float) else None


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
    except OSError, ValueError:
        return {}
    return raw if isinstance(raw, dict) else {}


def record_off(backup_dir: Path) -> None:
    _write(backup_dir, {**_current(backup_dir), "configured": False})


def record_ok(backup_dir: Path, *, name: str, size: int, sha256: str, now: float | None = None) -> None:
    ts = time.time() if now is None else now
    ok = {"at": _stamp(ts), "at_ts": ts, "name": name, "bytes": size, "sha256": sha256}
    _write(backup_dir, {**_current(backup_dir), "configured": True, "last_ok": ok})


def record_error(backup_dir: Path, what: str, *, now: float | None = None) -> None:
    ts = time.time() if now is None else now
    err = {"at": _stamp(ts), "at_ts": ts, "what": what[:200]}
    _write(backup_dir, {**_current(backup_dir), "configured": True, "last_error": err})


def warning(s: Status | None) -> str | None:
    """The one warning (not an alert): no copy configured."""
    return NOT_CONFIGURED if s is None or not s.configured else None


def alert(s: Status | None, max_age_h: float = MAX_AGE_H, *, now: float | None = None) -> Alert | None:
    if s is None or not s.configured:
        return None
    now = time.time() if now is None else now
    why = f" Last failure: {s.last_error}." if s.last_error and (s.last_error_at or 0) >= (s.last_ok_at or 0) else ""
    if s.last_ok_at is None:
        return Alert("offhost:none", f"ddra: no off-host backup copy has been made yet.{why}")
    age_h = (now - s.last_ok_at) / 3600
    if age_h <= max_age_h:
        return None
    day = datetime.fromtimestamp(s.last_ok_at, UTC).date().isoformat()
    return Alert(
        f"offhost:{day}", f"ddra: last good off-host backup copy is {age_h:.0f} h old (limit {max_age_h:.0f} h).{why}"
    )


def health(s: Status | None, max_age_h: float = MAX_AGE_H, *, now: float | None = None) -> str:
    """One short line for /healthz and `ddra-mac status`."""
    if (w := warning(s)) is not None:
        return w
    assert s is not None
    found = alert(s, max_age_h, now=now)
    if found is not None:
        return found.text.removeprefix("ddra: ").split(" Last failure")[0].rstrip(".")
    assert s.last_ok_at is not None
    age_h = ((time.time() if now is None else now) - s.last_ok_at) / 3600
    return f"ok, last good copy {age_h:.0f} h ago"


def health_fields(s: Status | None, max_age_h: float = MAX_AGE_H, *, now: float | None = None) -> dict[str, object]:
    """Added to the /healthz body. Never a failing check: a stale copy does not stop the service from working, and
    ddra-alert sends its own alert for it. "warnings" lists what to look at."""
    line = health(s, max_age_h, now=now)
    return {"offhost_backup": line, "warnings": [] if line.startswith("ok") else [f"offhost_backup: {line}"]}


def metrics(s: Status | None) -> list[Metric]:
    return [
        gauge(
            "ddra_backup_offhost_configured",
            "1 when the last backup ran with an off-host copy configured (DDRA_BACKUP_COPY_TO).",
            1 if s is not None and s.configured else 0,
        ),
        gauge(
            "ddra_backup_offhost_last_ok_timestamp_seconds",
            "Unix time of the last off-host copy that was read back and matched (absent when none).",
            None if s is None else s.last_ok_at,
        ),
    ]
