"""Alerts about the host rather than the service: the sandbox TLS certificates, the age of the newest backup, and
free disk space. Each check is off unless its setting is there, and each reads only local files.

- DOCKER_CERT_PATH (set for a remote sandbox engine): alert when `cert.pem` or `ca.pem` expires within
  CERT_WARN_DAYS (21), or cannot be read. After expiry the service cannot reach the engine (docs/REMOTE-SANDBOX.md).
- DDRA_BACKUP_DIR: alert when the newest `*.dump` there is older than DDRA_BACKUP_MAX_AGE_H (default 30 hours),
  or there is none: the nightly backup failed or did not run. In the same folder, the off-host copy's record
  (offhost/status.py): alert when a copy is configured and the last good one is older than
  DDRA_BACKUP_COPY_MAX_AGE_H (36 hours) or there is none; only a warning (printed, not sent) when none is configured.
- DDRA_ALERT_DISK_PATHS (colon-separated): alert when a file system has less than DISK_MIN_FREE (10%) free.

An hours setting that is not a positive number (`30h`) falls back to its default, with a printed warning
(`setting_warnings`). A check that fails is an alert of its own, so it never stops the other checks.
"""

import math
import shutil
import time
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path

from cryptography import x509

from ddra.mac.alerts import Alert
from ddra.offhost import status as offhost_status

CERT_WARN_DAYS = 21
CERT_FILES = ("cert.pem", "ca.pem")
BACKUP_MAX_AGE_H = 30.0
DISK_MIN_FREE = 0.10

Usage = Callable[[str], tuple[int, int, int]]  # path -> (total, used, free), as shutil.disk_usage


def cert_alerts(cert_path: str, *, now: datetime | None = None) -> list[Alert]:
    now = now or datetime.now(UTC)
    out: list[Alert] = []
    for name in CERT_FILES:
        try:
            cert = x509.load_pem_x509_certificate(Path(cert_path, name).read_bytes())
        except (OSError, ValueError) as exc:
            out.append(Alert(f"cert:{name}:unreadable", f"ddra: sandbox TLS {name} unreadable ({type(exc).__name__})"))
            continue
        left = cert.not_valid_after_utc - now
        if left < timedelta(days=CERT_WARN_DAYS):
            when = cert.not_valid_after_utc.date().isoformat()
            text = f"ddra: sandbox TLS {name} expires {when} ({max(left.days, 0)} days): make new certificates"
            out.append(Alert(f"cert:{name}:{when}", text))
    return out


def backup_alert(backup_dir: str, max_age_h: float, *, now: float | None = None) -> Alert | None:
    now = time.time() if now is None else now
    try:
        newest = max((p.stat().st_mtime for p in Path(backup_dir).glob("*.dump")), default=None)
    except OSError:
        newest = None
    if newest is None:
        return Alert("backup:none", f"ddra: no backup in {backup_dir}: the backup job failed or never ran")
    age_h = (now - newest) / 3600
    if age_h <= max_age_h:
        return None
    day = datetime.fromtimestamp(newest, UTC).date().isoformat()
    return Alert(f"backup:{day}", f"ddra: newest backup is {age_h:.0f} h old (limit {max_age_h:.0f} h)")


def disk_alerts(paths: list[str], usage: Usage = shutil.disk_usage) -> list[Alert]:
    out: list[Alert] = []
    for path in paths:
        try:
            total, _used, free = usage(path)
        except OSError:
            out.append(Alert(f"disk:{path}:unreadable", f"ddra: cannot read free space of {path}"))
            continue
        if total and free / total < DISK_MIN_FREE:
            out.append(Alert(f"disk:{path}", f"ddra: {path} has {free / total:.0%} free ({free // 2**20} MiB)"))
    return out


def check(env: Mapping[str, str], *, usage: Usage = shutil.disk_usage) -> list[Alert]:
    out: list[Alert] = []
    if cert_path := env.get("DOCKER_CERT_PATH", "").strip():
        out += _guarded("cert", lambda: cert_alerts(cert_path))
    if backup_dir := env.get("DDRA_BACKUP_DIR", "").strip():
        max_age = hours(env, "DDRA_BACKUP_MAX_AGE_H", BACKUP_MAX_AGE_H)
        out += _guarded("backup", lambda: _some(backup_alert(backup_dir, max_age)))
        copy_age = hours(env, "DDRA_BACKUP_COPY_MAX_AGE_H", offhost_status.MAX_AGE_H)
        out += _guarded("offhost", lambda: _some(offhost_status.safe_alert(Path(backup_dir), copy_age)))
    paths = [p for p in env.get("DDRA_ALERT_DISK_PATHS", "").split(":") if p.strip()]
    return out + _guarded("disk", lambda: disk_alerts(paths, usage))


HOURS_SETTINGS = {"DDRA_BACKUP_MAX_AGE_H": BACKUP_MAX_AGE_H, "DDRA_BACKUP_COPY_MAX_AGE_H": offhost_status.MAX_AGE_H}


def _parse_hours(raw: str) -> float | None:
    try:
        value = float(raw)
    except ValueError:
        return None
    return value if math.isfinite(value) and value > 0 else None


def hours(env: Mapping[str, str], name: str, default: float) -> float:
    """A number of hours from `env`; blank, or not a positive number: `default` (setting_warnings says so)."""
    raw = env.get(name, "").strip()
    return (_parse_hours(raw) if raw else None) or default


def setting_warnings(env: Mapping[str, str]) -> list[str]:
    """An hours setting that is set but not a positive number. Names the setting, not the value."""
    return [
        f"{name} is not a positive number of hours: using {default:g}"
        for name, default in HOURS_SETTINGS.items()
        if (raw := env.get(name, "").strip()) and _parse_hours(raw) is None
    ]


def _some(found: Alert | None) -> list[Alert]:
    return [found] if found is not None else []


def _guarded(name: str, run: Callable[[], list[Alert]]) -> list[Alert]:
    """One check's alerts; when the check itself fails, one alert that says so (its type, never its text)."""
    try:
        return run()
    except Exception as exc:  # one broken check must not stop the others
        return [Alert(f"check:{name}:failed", f"ddra: the {name} check failed ({type(exc).__name__})")]


def warnings(env: Mapping[str, str]) -> list[str]:
    """Printed by each pass, never sent: today only "no off-host copy configured"."""
    backup_dir = env.get("DDRA_BACKUP_DIR", "").strip()
    if not backup_dir:
        return []
    found = offhost_status.safe_warning(Path(backup_dir))
    return [found] if found else []
