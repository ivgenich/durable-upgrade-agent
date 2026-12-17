"""One ddra-serve per database: a Postgres session advisory lock, taken at start and held for the service's life.

The lock key is hashtext('ddra:serve'). It is taken on its own connection (autocommit, TCP keepalives, as the
executor slot's), before the service does any work: no schema step, no Docker sweep, no DBOS launch, no drain
loop, no poller, and no HTTP listener (uvicorn binds only after start-up). If another process holds it, start-up
fails with InstanceLockHeldError and ddra-serve exits non-zero. Advisory locks belong to one database, so two services
on two databases of the same server do not block each other.

When the process exits, Postgres drops the lock with its connection, so the next start can take it.

Losing the lock while running (the connection drops, Postgres restarts, or someone ends the backend) ends the
process through core/hard_exit, as a lost executor slot does. Once the lock is gone a second instance can start,
and two services would then drain the same inbox and both start and reap runs. Only stopping new work would still
leave this process's workflows, reaper and poller running next to the new one, so it stops. The supervisor restarts
it; the restart takes the lock again, or refuses if another instance took it meanwhile. Between the loss and the
next watch tick (WATCH_S), /healthz reports the lock as failing.
"""

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import psycopg

from ddra.core import hard_exit
from ddra.storage import heartbeat
from ddra.storage.db import connect

LOCK_NAME = "ddra:serve"
WATCH_S = 15.0
CONNECT_TIMEOUT_S = 10

log = logging.getLogger(__name__)

# pg_locks splits the bigint key in classid (high 32 bits) and objid (low 32 bits); objsubid 1 is the one-key form.
HELD_SQL = (
    "SELECT EXISTS (SELECT 1 FROM pg_locks WHERE locktype = 'advisory' AND granted AND pid = %s"
    " AND database = (SELECT oid FROM pg_database WHERE datname = current_database())"
    " AND objsubid = 1 AND ((classid::bigint << 32) | objid::bigint) = hashtext(%s)::bigint)"
)


class InstanceLockHeldError(RuntimeError):
    """Another process holds the instance lock on this database."""


@dataclass
class InstanceLock:
    conn: psycopg.Connection[Any]
    backend_pid: int
    _stop: threading.Event = field(default_factory=threading.Event)

    def held(self) -> bool:
        """Ask on the lock's own connection; False when it no longer answers."""
        try:
            row = self.conn.execute(HELD_SQL, (self.backend_pid, LOCK_NAME)).fetchone()
        except psycopg.Error:
            return False
        return bool(row and row[0])

    def watch(self, *, interval_s: float = WATCH_S, on_lost: Callable[[str], None] = hard_exit.die) -> None:
        """Check the lock every interval_s from a daemon thread; call on_lost once when it is gone."""

        def run() -> None:
            while not self._stop.wait(interval_s):
                if not self.held() and not self._stop.is_set():
                    on_lost(
                        "instance lock lost (the lock connection dropped or the lock was released); exiting so a "
                        "second ddra-serve cannot run next to this one"
                    )
                    return

        threading.Thread(target=run, name="ddra-instance-lock-watch", daemon=True).start()

    def release(self) -> None:
        """Stop the watch and close the connection: Postgres drops the lock with it."""
        self._stop.set()
        self.conn.close()


def acquire(database_url: str) -> InstanceLock:
    """Take the lock or raise InstanceLockHeldError naming the holder as far as the database knows it."""
    conn: psycopg.Connection[Any] = psycopg.connect(
        database_url,
        autocommit=True,
        connect_timeout=CONNECT_TIMEOUT_S,
        keepalives=1,
        keepalives_idle=30,
        keepalives_interval=10,
        keepalives_count=3,
    )
    row = conn.execute("SELECT pg_try_advisory_lock(hashtext(%s)), pg_backend_pid()", (LOCK_NAME,)).fetchone()
    if row and row[0]:
        return InstanceLock(conn, int(str(row[1])))
    conn.close()
    raise InstanceLockHeldError(_held_message(database_url))


def _held_message(database_url: str) -> str:
    base = "another ddra-serve already holds the instance lock on this database; refusing to start a second one"
    try:
        with connect(database_url, connect_timeout=CONNECT_TIMEOUT_S) as conn:
            beat = heartbeat.last(conn)
    except psycopg.Error:
        beat = None
    if beat is None:
        return base
    return (
        f"{base} (its heartbeat: pid {beat.pid}, last beat {beat.age_s:.0f} s ago). "
        "Stop that one before starting another."
    )
