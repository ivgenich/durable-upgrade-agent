"""One ddra-serve per database: a Postgres session advisory lock, taken at start and held for the service's life.

The lock key is hashtext('ddra:serve'). It is taken on its own connection (storage/lock_conn.py: keepalives on both
ends, application_name 'ddra-serve-lock'), before the service does any work: no schema step, no Docker sweep, no
DBOS launch, no drain loop, no poller, and no HTTP listener (uvicorn binds only after start-up). Advisory locks
belong to one database, so two services on two databases of the same server do not block each other.

When the lock is held by another backend:
- If the holder looks alive, start-up fails at once with InstanceLockHeldError, naming the holder's backend pid and
  application name from pg_locks and pg_stat_activity.
- If the holder looks stale, start-up waits up to STALE_WAIT_S for Postgres to drop it, logging each try. This is
  the case after a network break: the old process is gone, but the server keeps its backend, and the lock, until
  its keepalives notice. A live holder's watch runs a query every WATCH_S, so a holder backend idle for longer than
  STALE_ACTIVITY_S looks stale. When that idle time is not visible (another role, without pg_read_all_stats), the
  heartbeat decides: none, or older than STALE_BEAT_S (beats come every 60 s), looks stale.

When the process exits, Postgres drops the lock with its connection, so the next start can take it.

Losing the lock while running (the connection drops, Postgres restarts, or someone ends the backend) ends the
process through core/hard_exit, as a lost executor slot does. Once the lock is gone a second instance can start,
and two services would then drain the same inbox and both start and reap runs. Only stopping new work would still
leave this process's workflows, reaper and poller running next to the new one, so it stops. The supervisor restarts
it. Each watch check is bounded by CHECK_TIMEOUT_S, so a connection that hangs on a query counts as lost too.
"""

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import psycopg

from ddra.app.db_wait import wait_for_postgres
from ddra.core import hard_exit
from ddra.storage import heartbeat
from ddra.storage.db_errors import is_connection_loss
from ddra.storage.lock_conn import connect_for_lock

LOCK_NAME = "ddra:serve"
APPLICATION_NAME = "ddra-serve-lock"
WATCH_S = 15.0
CHECK_TIMEOUT_S = 30.0
STALE_ACTIVITY_S = 3 * WATCH_S
STALE_BEAT_S = 150.0
STALE_WAIT_S = 300.0
STALE_POLL_S = 5.0

log = logging.getLogger(__name__)

# pg_locks splits the bigint key in classid (high 32 bits) and objid (low 32 bits); objsubid 1 is the one-key form.
_KEY = (
    "l.locktype = 'advisory' AND l.granted AND l.objsubid = 1"
    " AND l.database = (SELECT oid FROM pg_database WHERE datname = current_database())"
    " AND ((l.classid::bigint << 32) | l.objid::bigint) = hashtext(%s)::bigint"
)
HELD_SQL = f"SELECT EXISTS (SELECT 1 FROM pg_locks l WHERE l.pid = %s AND {_KEY})"  # noqa: S608 - fixed SQL
HOLDER_SQL = (
    "SELECT l.pid, a.application_name, a.state, EXTRACT(EPOCH FROM now() - a.state_change)"  # noqa: S608 - fixed SQL
    f" FROM pg_locks l LEFT JOIN pg_stat_activity a ON a.pid = l.pid WHERE {_KEY} LIMIT 1"
)


class InstanceLockHeldError(RuntimeError):
    """Another process holds the instance lock on this database."""


_refused = threading.Event()


def refused() -> bool:
    """Did this process refuse to start because the lock was held? (serve.py: a fast failure, however long it
    waited.)"""
    return _refused.is_set()


def clear_refused() -> None:
    _refused.clear()


@dataclass(frozen=True)
class Holder:
    pid: int
    application_name: str | None
    idle_s: float | None  # seconds since its last state change; None: not visible to this role
    state: str | None = None  # pg_stat_activity.state: idle, active, ...

    def describe(self) -> str:
        change = (
            ""
            if self.idle_s is None
            else f", state {self.state or 'unknown'}, last state change {self.idle_s:.0f} s ago"
        )
        return f"backend pid {self.pid}, application {self.application_name or 'unknown'}{change}"


def looks_stale(
    holder: Holder | None,
    beat_age_s: float | None,
    *,
    stale_activity_s: float = STALE_ACTIVITY_S,
    stale_beat_s: float = STALE_BEAT_S,
) -> bool:
    """True when the holder is probably a dead client's backend that Postgres has not dropped yet."""
    if holder is None:
        return True  # released between the try and the read: try again
    if holder.idle_s is not None:
        return holder.idle_s > stale_activity_s
    return beat_age_s is None or beat_age_s > stale_beat_s


@dataclass
class InstanceLock:
    conn: psycopg.Connection[Any]
    backend_pid: int
    started_at: datetime  # the database's clock when the lock was taken
    _stop: threading.Event = field(default_factory=threading.Event)

    def held(self) -> bool:
        """Ask on the lock's own connection; False when it no longer answers."""
        try:
            row = self.conn.execute(HELD_SQL, (self.backend_pid, LOCK_NAME)).fetchone()
        except psycopg.Error:
            return False
        return bool(row and row[0])

    def held_within(self, timeout_s: float) -> bool:
        """held(), but False when the answer takes longer than timeout_s (a hung connection)."""
        answer: list[bool] = []
        t = threading.Thread(target=lambda: answer.append(self.held()), name="ddra-instance-lock-check", daemon=True)
        t.start()
        t.join(timeout_s)
        return bool(answer and answer[0])

    def watch(
        self,
        *,
        interval_s: float = WATCH_S,
        timeout_s: float = CHECK_TIMEOUT_S,
        on_lost: Callable[[str], None] = hard_exit.die,
    ) -> None:
        """Check the lock every interval_s from a daemon thread; call on_lost once when it is gone."""

        def run() -> None:
            while not self._stop.wait(interval_s):
                if not self.held_within(timeout_s) and not self._stop.is_set():
                    on_lost(
                        "instance lock lost (the lock connection dropped, hung, or the lock was released); exiting "
                        "so a second ddra-serve cannot run next to this one"
                    )
                    return

        threading.Thread(target=run, name="ddra-instance-lock-watch", daemon=True).start()

    def release(self) -> None:
        """Stop the watch and close the connection: Postgres drops the lock with it."""
        self._stop.set()
        self.conn.close()


def _holder(conn: psycopg.Connection[Any]) -> Holder | None:
    row = conn.execute(HOLDER_SQL, (LOCK_NAME,)).fetchone()
    if row is None or row[0] is None:
        return None
    since = None if row[3] is None else float(str(row[3]))
    return Holder(
        int(str(row[0])),
        None if row[1] is None else str(row[1]),
        since,
        None if row[2] is None else str(row[2]),
    )


def _beat_age(conn: psycopg.Connection[Any]) -> float | None:
    try:
        beat = heartbeat.last(conn)
    except psycopg.errors.UndefinedTable, psycopg.errors.InsufficientPrivilege:
        return None  # a fresh database (the schema comes after the lock), or a role that cannot read it
    return None if beat is None else beat.age_s


def _refusal(holder: Holder | None, waited_s: float) -> str:
    who = holder.describe() if holder else "holder unknown"
    waited = f"; waited {waited_s:.0f} s for a stale holder" if waited_s >= 1 else ""
    return (
        f"another process holds the ddra-serve instance lock on this database ({who}{waited}); refusing to start "
        "a second ddra-serve. Stop it before starting another; if it is gone, see docs/OPERATIONS.md "
        '"One instance per database".'
    )


def acquire(
    database_url: str,
    *,
    wait_s: float = STALE_WAIT_S,
    poll_s: float = STALE_POLL_S,
    stale_activity_s: float = STALE_ACTIVITY_S,
    stale_beat_s: float = STALE_BEAT_S,
    sleep: Callable[[float], None] = time.sleep,
    now: Callable[[], float] = time.monotonic,
) -> InstanceLock:
    """Take the lock, waiting up to wait_s while the holder looks stale; else raise InstanceLockHeldError."""
    conn = connect_for_lock(database_url, APPLICATION_NAME)
    start = now()
    try:
        while True:
            row = conn.execute(
                "SELECT pg_try_advisory_lock(hashtext(%s)), pg_backend_pid(), now()", (LOCK_NAME,)
            ).fetchone()
            assert row is not None
            if row[0]:
                assert isinstance(row[2], datetime)
                return InstanceLock(conn, int(str(row[1])), row[2])
            holder = _holder(conn)
            stale = looks_stale(holder, _beat_age(conn), stale_activity_s=stale_activity_s, stale_beat_s=stale_beat_s)
            waited = now() - start
            if not stale or waited >= wait_s:
                _refused.set()
                raise InstanceLockHeldError(_refusal(holder, waited))
            log.warning(
                "instance lock held by a holder that looks stale (%s); waiting for Postgres to drop it, %.0f of %.0f s",
                holder.describe() if holder else "released meanwhile",
                waited,
                wait_s,
            )
            sleep(poll_s)
    except BaseException:
        conn.close()
        raise


def acquire_when_reachable(database_url: str) -> InstanceLock:
    """acquire(), waiting for Postgres again (app/db_wait.py) if it drops before or during the attempt."""
    while True:
        try:
            return acquire(database_url)
        except psycopg.Error as exc:
            if not is_connection_loss(exc):
                raise
            log.warning("Postgres went away while taking the instance lock; waiting for it")
            wait_for_postgres(database_url)
