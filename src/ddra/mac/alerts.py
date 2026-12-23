"""Alert conditions, checked every 5 minutes by the `com.ddra.alert` agent, each sent as a notification at once:

- a stuck run (not finished, no step for 2 hours);
- spend over 80% of DDRA_BUDGET_USD_PER_DAY in the last 24 hours (no cap set: no spend alert);
- a run waiting to start (the active-run limit) for over DDRA_ALERT_WAITING_H (6 hours): the service is not
  starting runs, or the limit is too low for the load;
- a run a daily cap has held for as long (mac/held_runs.py): it starts by itself, or the operator raises the cap;
- a run the model API refused (`model_refused`), or the last runs all failed (mac/failed_runs.py);
- the service down: no heartbeat for over 30 minutes, or none ever;
- the database not reachable, or refusing our settings (`database_down`), or not answering in time
  (`database_slow`): checked without the database, so it is sent while Postgres is down.

The same alert is not repeated within REPEAT_S; the sent log is a small JSON file next to the backups.
"""

import json
import math
import os
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from ddra.mac import held_runs
from ddra.mac.report import DOWN_AFTER_S, Summary

SPEND_SHARE = 0.8
REPEAT_S = 6 * 3600.0
WAITING_AFTER_S = 6 * 3600.0  # DDRA_ALERT_WAITING_H's default
FORGET_S = 7 * 24 * 3600.0


@dataclass(frozen=True)
class Alert:
    key: str  # what makes two alerts "the same one"
    text: str


def check(s: Summary, *, now: datetime | None = None, waiting_after_s: float = WAITING_AFTER_S) -> list[Alert]:
    day = (now or datetime.now(UTC)).strftime("%Y-%m-%d")
    out = [
        Alert(f"stuck:{r.run_id}", f"Run stuck in {r.state} for {r.idle_s / 3600:.1f} h: {r.run_id}") for r in s.stuck
    ]
    if (w := s.oldest_waiting) is not None and w.waited_s > waiting_after_s:
        text = (
            f"Run waiting to start for {w.waited_s / 3600:.1f} h ({s.waiting} waiting): {w.run_id}. Check that "
            "ddra-serve is running and its log, or raise DDRA_MAX_ACTIVE_RUNS"
        )
        out.append(Alert(f"waiting:{w.run_id}", text))
    out += [Alert(key, text) for key, text in held_runs.alert_texts(s.held, waiting_after_s)]
    out += [Alert(f.key, f.text) for f in (s.refused, s.failing) if f is not None]
    cap = s.daily_cap_usd
    if cap and s.spend_usd >= SPEND_SHARE * cap:
        share = s.spend_usd / cap
        out.append(Alert(f"spend:{day}", f"Spend ${s.spend_usd:.2f} is {share:.0%} of the ${cap:.2f} daily cap"))
    if s.beat is None:
        out.append(Alert("down:never", "No heartbeat: ddra-serve has never run against this database"))
    elif s.beat.age_s > DOWN_AFTER_S:
        out.append(
            Alert(
                f"down:{s.beat.started_at.isoformat()}",
                f"ddra-serve is down: no heartbeat for {s.beat.age_s / 60:.0f} min",
            )
        )
    return out


def database_down(why: str, *, lost: bool, restart: str = "run ddra-mac install") -> Alert:
    """The one alert that needs no database. `why` is the error's type name, never its text (it may hold the URL).
    `lost`: Postgres is down or unreachable (storage/db_errors.py); otherwise it answered and refused our settings
    (a wrong password, database or role) or another database error. `restart`: how to start the service again on
    this platform (the Linux alert job passes its own)."""
    if lost:
        return Alert(
            "db:unreachable",
            f"ddra: database not reachable ({why}). Start Postgres; if the service gave up, {restart}.",
        )
    return Alert(
        "db:error",
        f"ddra: database error ({why}): check DDRA_DATABASE_URL (password, database name, role), then {restart}.",
    )


def database_slow(why: str, *, restart: str = "run ddra-mac install") -> Alert:
    """The database took the connection but did not answer in time (mac/db_read.py): hung, a lock held, or a full
    disk. `why` is the error's type name."""
    return Alert(
        "db:timeout",
        f"ddra: database did not answer in time ({why}). Check Postgres (load, locks, disk space); "
        f"if the service gave up, {restart}.",
    )


def _read(log: Path, now: float) -> dict[str, float]:
    """The sent log. Missing, unreadable or malformed: empty (`state_problem` says why), so a bad file can mean
    repeats, never silence."""
    try:
        raw = json.loads(log.read_text())
    except OSError, ValueError, RecursionError:
        return {}
    if not isinstance(raw, dict):
        return {}
    return {k: float(t) for k, t in raw.items() if _time(t) and now - float(t) < FORGET_S}


def _time(t: object) -> bool:
    return isinstance(t, int | float) and not isinstance(t, bool) and math.isfinite(t)


def state_problem(log: Path) -> str | None:
    """One line when the sent log exists but cannot be used (it is then read as empty); None when it is fine."""
    try:
        raw = json.loads(log.read_text())
    except FileNotFoundError:
        return None
    except OSError as exc:
        return f"alert state {log} cannot be read ({type(exc).__name__}): read as empty"
    except ValueError, RecursionError:
        return f"alert state {log} is not valid JSON: read as empty"
    if not isinstance(raw, dict) or not all(_time(t) for t in raw.values()):
        return f"alert state {log} is not a JSON object of times: read as empty"
    return None


def state_unwritable(log: Path, why: str) -> Alert:
    """Sent when the sent log cannot be written: every alert then repeats at each pass."""
    return Alert(
        "state:unwritable",
        f"ddra: alert state cannot be written ({why}) at {log}: alerts repeat at every pass until it can.",
    )


def pending(alerts: list[Alert], log: Path, *, now: float) -> list[Alert]:
    """The alerts not sent within REPEAT_S. Records nothing: call `record` for each one once it is sent."""
    sent = _read(log, now)
    return [a for a in alerts if now - sent.get(a.key, -REPEAT_S - 1) > REPEAT_S]


def record(log: Path, keys: list[str], *, now: float) -> None:
    """Mark `keys` as sent now, and drop entries older than FORGET_S. The file is replaced in one step, so a pass
    stopped while writing leaves the old log, never a broken one."""
    sent = {**_read(log, now), **dict.fromkeys(keys, now)}
    log.parent.mkdir(parents=True, exist_ok=True)
    tmp = log.with_name(f".{log.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(sent, indent=1, sort_keys=True))
    tmp.replace(log)


def due(alerts: list[Alert], log: Path, *, now: float) -> list[Alert]:
    """The alerts not sent within REPEAT_S, and record them as sent now (the Mac agent: a local notification)."""
    fresh = pending(alerts, log, now=now)
    record(log, [a.key for a in fresh], now=now)
    return fresh
