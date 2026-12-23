"""The last 24 hours for one person: runs by end state, spend, errors, stuck runs, and whether the service is alive.

A run is stuck when it is not finished and nothing recorded a step for STUCK_AFTER_S (2 h). A live run records a step
at least every wait poll (15 min at most) and during a repair round every model call and check, so 2 h of silence
means nothing is running it. A run waiting for the active-run limit (storage/admission.py) has no workflow yet and is
not stuck; the oldest one's wait is reported on its own (`oldest_waiting`), apart from the runs parked because their
repo left the allowlist (`waiting_unlisted`) and those a daily cap holds (`held`, mac/held_runs.py). Steps are read
from DBOS's own tables (schema `dbos`, the run's workflow and its child rounds, through DBOS's primary key); the run
row's own updated_at counts too.
"""

from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal

from ddra.mac import failed_runs, held_runs
from ddra.mac.held_runs import HeldRun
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
    held: list[HeldRun] = field(default_factory=list)  # waiting runs a daily cap holds
    oldest_waiting: WaitingRun | None = None
    refused: failed_runs.Refused | None = None  # the model API refuses the key, the credit or the model id
    failing: failed_runs.Failing | None = None  # the last runs all failed for a reason of the service's own
    beat: heartbeat.Beat | None = None

    @property
    def alive(self) -> bool:
        return self.beat is not None and self.beat.age_s <= DOWN_AFTER_S


def _to_float(value: object) -> float:
    return float(value) if isinstance(value, (Decimal, int, float)) else 0.0


def _has_dbos(conn: Conn) -> bool:
    row = conn.execute("SELECT to_regclass('dbos.operation_outputs') IS NOT NULL").fetchone()
    return bool(row and row[0])


# The steps of each active run: its own workflow and every workflow it started whose id is `<run id>-...` (the
# repair rounds, DBOS's default child id; a successor run started from the workflow has its own run id and does not
# count). DBOS records each child on a step row of its parent (child_workflow_id), in the same transaction as the
# child's status row (dbos/_sys_db.py), so the children are found by walking those rows down from the run. Every
# read is `workflow_uuid = <id>`, which DBOS's primary key (workflow_uuid, function_id) answers: no scan of
# dbos.operation_outputs. A prefix range on workflow_uuid cannot replace the walk: the column sorts by the
# database's collation; under en_US.utf8 `<run id>-7` sorts after `<run id>.`, so the range misses children.
# starts_with, not LIKE: run ids hold `_` (repo names), a LIKE wildcard. OFFSET 0 keeps each lookup a per-id index
# read: the planner may not merge it into a join that scans the table.
STUCK_DBOS_SQL = """
WITH RECURSIVE r AS (SELECT run_id, state, updated_at FROM repair_runs WHERE NOT terminal AND NOT waiting),
wf(run_id, workflow_uuid) AS (
  SELECT run_id, run_id FROM r
  UNION
  SELECT wf.run_id, c.child_workflow_id FROM wf CROSS JOIN LATERAL (
    SELECT o.child_workflow_id FROM dbos.operation_outputs o
    WHERE o.workflow_uuid = wf.workflow_uuid AND starts_with(o.child_workflow_id, wf.run_id || '-') OFFSET 0) c
),
steps AS (
  SELECT wf.run_id, max(m.ms) AS ms FROM wf CROSS JOIN LATERAL (
    SELECT max(coalesce(o.completed_at_epoch_ms, o.started_at_epoch_ms)) AS ms FROM dbos.operation_outputs o
    WHERE o.workflow_uuid = wf.workflow_uuid) m
  GROUP BY wf.run_id
)
SELECT run_id, state, idle FROM (
  SELECT r.run_id, r.state, EXTRACT(EPOCH FROM now() - greatest(
    r.updated_at, to_timestamp(s.ms / 1000.0), to_timestamp(w.updated_at / 1000.0))) AS idle
  FROM r LEFT JOIN steps s USING (run_id) LEFT JOIN dbos.workflow_status w ON w.workflow_uuid = r.run_id
) t WHERE idle > %s ORDER BY idle DESC
"""
STUCK_PLAIN_SQL = (
    "SELECT run_id, state, idle FROM (SELECT run_id, state, EXTRACT(EPOCH FROM now() - updated_at) AS idle"
    " FROM repair_runs WHERE NOT terminal AND NOT waiting) t WHERE idle > %s ORDER BY idle DESC"
)


def stuck_runs(conn: Conn, stuck_after_s: float = STUCK_AFTER_S) -> list[StuckRun]:
    sql = STUCK_DBOS_SQL if _has_dbos(conn) else STUCK_PLAIN_SQL
    rows = conn.execute(sql, (stuck_after_s,)).fetchall()
    return [StuckRun(str(r), str(s), _to_float(i)) for r, s, i in rows]


# One query for all waiting runs. It reads audit_events through its index by run and kind (migration 0004).
WAITING_SQL = (
    "WITH w AS (SELECT run_id, created_at FROM repair_runs WHERE waiting AND NOT terminal),"
    " e AS (SELECT DISTINCT ON (a.run_id) a.run_id, a.kind, a.created_at, a.data FROM audit_events a"
    "  WHERE a.run_id IN (SELECT run_id FROM w) AND a.kind = ANY(%s) ORDER BY a.run_id, a.id DESC)"
    " SELECT w.run_id, EXTRACT(EPOCH FROM now() - greatest(w.created_at,"
    "  CASE WHEN e.kind = 'waiting_capped' THEN coalesce((e.data->>'since')::timestamptz, e.created_at)"
    "       WHEN e.kind IN ('waiting_listed', 'waiting_uncapped') THEN e.created_at END)),"
    " coalesce(e.kind = ANY(%s), false),"
    " CASE WHEN e.kind = 'waiting_capped' THEN e.data->>'kind' END, e.data->>'cap'"
    " FROM w LEFT JOIN e USING (run_id)"
)


def waiting_params() -> tuple[list[str], list[str]]:
    return list(admission.PARKING), list(admission.UNLISTED)


def waiting_runs(conn: Conn) -> tuple[int, WaitingRun | None, int, list[HeldRun]]:
    """Runs waiting for a place under the active-run limit: how many could start, the one of those that has waited
    longest (from its creation, or from when its repo was listed again or its cap had room again), how many are parked
    because their repo is off the allowlist, and the runs a daily cap holds (storage/admission.py records each)."""
    rows = conn.execute(WAITING_SQL, waiting_params()).fetchall()
    held = [HeldRun(str(r), str(kind), str(cap), _to_float(s)) for r, s, _, kind, cap in rows if kind is not None]
    ready = [WaitingRun(str(r), _to_float(s)) for r, s, unlisted, kind, _ in rows if not unlisted and kind is None]
    oldest = max(ready, key=lambda w: (w.waited_s, w.run_id), default=None)
    return len(ready), oldest, len(rows) - len(ready) - len(held), held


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
    out.waiting, out.oldest_waiting, out.waiting_unlisted, out.held = waiting_runs(conn)
    out.refused, out.failing = failed_runs.refused(conn), failed_runs.failing(conn)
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
    if s.held:
        lines.append(held_runs.line(s.held))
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
