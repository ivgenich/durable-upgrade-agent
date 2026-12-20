"""The last 24 hours for one person: runs by end state, spend, errors, stuck runs, and whether the service is alive.

A run is stuck when it is not finished and nothing recorded a step for STUCK_AFTER_S (2 h). A live run records a
step at least every wait poll (15 min at most) and during a repair round every model call and check, so 2 h of
silence means nothing is running it. A run waiting for the active-run limit (storage/admission.py) has no workflow
yet and is not stuck; the oldest one's wait is reported on its own (`oldest_waiting`), apart from the runs parked
because their repo left the allowlist (`waiting_unlisted`). Steps are read from DBOS's own tables (schema `dbos`,
the run's workflow and its child rounds); the run row's own updated_at counts too.
"""

from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal

from ddra.storage import admission, heartbeat
from ddra.storage.db import Conn

DAY_S = 24 * 3600
STUCK_AFTER_S = 2 * 3600
DOWN_AFTER_S = 30 * 60


@dataclass(frozen=True)
class StuckRun:
    run_id: str
    state: str
    idle_s: float


@dataclass(frozen=True)
class WaitingRun:
    run_id: str
    waited_s: float


@dataclass
class Summary:
    ended: dict[str, int] = field(default_factory=dict)  # end state -> runs that ended in the window
    active: dict[str, int] = field(default_factory=dict)  # state -> runs not finished
    spend_usd: float = 0.0
    daily_cap_usd: float | None = None
    errors: dict[str, int] = field(default_factory=dict)  # "FAILED <reason>" / "inbox dead" -> count
    stuck: list[StuckRun] = field(default_factory=list)
    waiting: int = 0  # runs waiting for a place under the active-run limit
    waiting_unlisted: int = 0  # waiting runs parked because their repo is off the allowlist
    oldest_waiting: WaitingRun | None = None
    beat: heartbeat.Beat | None = None

    @property
    def alive(self) -> bool:
        return self.beat is not None and self.beat.age_s <= DOWN_AFTER_S


def _to_float(value: object) -> float:
    return float(value) if isinstance(value, (Decimal, int, float)) else 0.0


def _has_dbos(conn: Conn) -> bool:
    row = conn.execute("SELECT to_regclass('dbos.operation_outputs') IS NOT NULL").fetchone()
    return bool(row and row[0])


def stuck_runs(conn: Conn, stuck_after_s: float = STUCK_AFTER_S) -> list[StuckRun]:
    if _has_dbos(conn):
        last_step = (
            "(SELECT max(coalesce(o.completed_at_epoch_ms, o.started_at_epoch_ms)) FROM dbos.operation_outputs o"
            # A child's id is `<run id>-<n>`. A prefix test, not LIKE: run ids hold `_` (repo names), a LIKE wildcard.
            # starts_with cannot use an index, so this scans dbos.operation_outputs per active run (about 10 s at 2M
            # rows and 20 runs; mac/db_read.py's STATEMENT_S allows for it). To fix later: a query that can use an
            # index on workflow_uuid (a range test, checked against the column's collation).
            " WHERE o.workflow_uuid = r.run_id OR starts_with(o.workflow_uuid, r.run_id || '-'))"
        )
        status = "(SELECT w.updated_at FROM dbos.workflow_status w WHERE w.workflow_uuid = r.run_id)"
        last = f"greatest(r.updated_at, to_timestamp({last_step} / 1000.0), to_timestamp({status} / 1000.0))"
    else:
        last = "r.updated_at"
    rows = conn.execute(
        f"SELECT run_id, state, idle FROM (SELECT r.run_id, r.state, EXTRACT(EPOCH FROM now() - {last}) AS idle"  # noqa: S608 - fixed SQL
        " FROM repair_runs r WHERE NOT r.terminal AND NOT r.waiting) t WHERE idle > %s ORDER BY idle DESC",
        (stuck_after_s,),
    ).fetchall()
    return [StuckRun(str(r), str(s), _to_float(i)) for r, s, i in rows]


# One scan of audit_events for all waiting runs (it has no index on run_id; one would need a migration, left for a
# later release). A per-run lookup would scan it once per waiting run.
WAITING_SQL = (
    "WITH w AS (SELECT run_id, created_at FROM repair_runs WHERE waiting AND NOT terminal),"
    " e AS (SELECT DISTINCT ON (a.run_id) a.run_id, a.kind, a.created_at FROM audit_events a"
    "  WHERE a.run_id IN (SELECT run_id FROM w) AND a.kind = ANY(%s) ORDER BY a.run_id, a.id DESC)"
    " SELECT w.run_id, EXTRACT(EPOCH FROM now() - greatest(w.created_at,"
    "  CASE WHEN e.kind = 'waiting_listed' THEN e.created_at END)), coalesce(e.kind = ANY(%s), false)"
    " FROM w LEFT JOIN e USING (run_id)"
)


def waiting_params() -> tuple[list[str], list[str]]:
    return list(admission.PARKING), list(admission.UNLISTED)


def waiting_runs(conn: Conn) -> tuple[int, WaitingRun | None, int]:
    """Runs waiting for a place under the active-run limit: how many could start, the one of those that has waited
    longest (from its creation, or from when its repo was listed again), and how many are parked because their repo
    is off the allowlist (storage/admission.py records both)."""
    rows = conn.execute(WAITING_SQL, waiting_params()).fetchall()
    ready = [WaitingRun(str(run_id), _to_float(waited)) for run_id, waited, unlisted in rows if not unlisted]
    oldest = max(ready, key=lambda w: (w.waited_s, w.run_id), default=None)
    return len(ready), oldest, len(rows) - len(ready)


def gather(
    conn: Conn, *, daily_cap_usd: float | None = None, window_s: float = DAY_S, stuck_after_s: float = STUCK_AFTER_S
) -> Summary:
    out = Summary(daily_cap_usd=daily_cap_usd)
    since = "now() - make_interval(secs => %s)"
    for state, n in conn.execute(
        f"SELECT state, count(*) FROM repair_runs WHERE terminal AND updated_at > {since} GROUP BY state",  # noqa: S608
        (window_s,),
    ).fetchall():
        out.ended[str(state)] = int(str(n))
    for state, n in conn.execute("SELECT state, count(*) FROM repair_runs WHERE NOT terminal GROUP BY state"):
        out.active[str(state)] = int(str(n))
    row = conn.execute(f"SELECT coalesce(sum(usd), 0) FROM usage_records WHERE created_at > {since}", (window_s,))  # noqa: S608
    out.spend_usd = _to_float((row.fetchone() or (0,))[0])
    errors: Counter[str] = Counter()
    for state, reason in conn.execute(
        f"SELECT state, coalesce(reason_code, '') FROM repair_runs WHERE terminal AND updated_at > {since}"  # noqa: S608
        " AND (state = 'FAILED' OR reason_code LIKE 'internal_error%%' OR reason_code LIKE 'workflow_%%')",
        (window_s,),
    ).fetchall():
        errors[f"{state} {reason}".strip()] += 1
    dead = conn.execute(f"SELECT count(*) FROM webhook_inbox WHERE dead_at > {since}", (window_s,)).fetchone()  # noqa: S608
    if dead and int(str(dead[0])):
        errors["inbox delivery dead"] = int(str(dead[0]))
    out.errors = dict(errors)
    out.stuck = stuck_runs(conn, stuck_after_s)
    out.waiting, out.oldest_waiting, out.waiting_unlisted = waiting_runs(conn)
    out.beat = heartbeat.last(conn)
    conn.commit()
    return out


def _counts(d: dict[str, int]) -> str:
    return ", ".join(f"{k} {v}" for k, v in sorted(d.items())) or "none"


def service_line(s: Summary) -> str:
    if s.beat is None:
        return "service: no heartbeat yet (it has never run against this database)"
    minutes = s.beat.age_s / 60
    word = "alive" if s.alive else "DOWN"
    return (
        f"service: {word}, last heartbeat {minutes:.0f} min ago ({s.beat.version}, {s.beat.ingest}, pid {s.beat.pid})"
    )


def spend_line(s: Summary) -> str:
    cap = f" of the ${s.daily_cap_usd:.2f} daily cap" if s.daily_cap_usd else " (no daily cap set)"
    return f"spend: ${s.spend_usd:.2f}{cap}"


def as_text(s: Summary) -> str:
    lines = [
        "ddra, last 24 hours",
        service_line(s),
        f"runs ended: {_counts(s.ended)}",
        f"runs in flight: {_counts(s.active)}",
        spend_line(s),
        f"errors: {_counts(s.errors)}",
        f"stuck runs (no step for 2 h): {len(s.stuck) or 'none'}",
    ]
    lines += [f"  {r.run_id} {r.state}, idle {r.idle_s / 3600:.1f} h" for r in s.stuck]
    if s.oldest_waiting is not None:
        w = s.oldest_waiting
        lines.append(f"waiting to start: {s.waiting}, the oldest for {w.waited_s / 3600:.1f} h: {w.run_id}")
    if s.waiting_unlisted:
        lines.append(f"waiting, repo not listed: {s.waiting_unlisted} (they start if their repo is listed again)")
    return "\n".join(lines)


def one_line(s: Summary) -> str:
    """For a notification: short enough to read at a glance."""
    ended = sum(s.ended.values())
    alive = "alive" if s.alive else "DOWN"
    return (
        f"{alive}; {ended} runs ended, {sum(s.active.values())} in flight; ${s.spend_usd:.2f} spent; "
        f"{sum(s.errors.values())} errors; {len(s.stuck)} stuck"
    )
