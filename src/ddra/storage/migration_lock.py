"""The advisory lock that lets one starter migrate at a time (storage/migrate.py).

pg_try_advisory_lock in a loop, never a blocking wait: a starter that cannot get the lock says so in the log, and
gives up after `wait_s` with a clear error instead of hanging start-up.
"""

import logging
import time

from ddra.storage.db import Conn

log = logging.getLogger(__name__)
KEY = "ddra:schema-migrations"  # hashtext() of this is the lock key
WAIT_S = 300.0
POLL_S = 1.0
LOG_EVERY_S = 15.0


class LockTimeoutError(RuntimeError):
    pass


def acquire(conn: Conn, *, wait_s: float = WAIT_S, poll_s: float = POLL_S) -> None:
    """Session lock. The caller must have no transaction open; none is left open."""
    start = time.monotonic()
    logged = 0.0
    while True:
        row = conn.execute("SELECT pg_try_advisory_lock(hashtext(%s))", (KEY,)).fetchone()
        conn.commit()
        if row is not None and row[0]:
            return
        waited = time.monotonic() - start
        if waited >= wait_s:
            raise LockTimeoutError(
                f"gave up after {wait_s:g} s waiting for the schema-migration lock. Another ddra process is"
                " migrating this database, or one is stuck holding the lock: look for it in pg_stat_activity"
                " (pg_locks, locktype advisory)."
            )
        if waited - logged >= LOG_EVERY_S or logged == 0.0:
            log.warning("waiting for the schema-migration lock (another process holds it, %.0f s so far)", waited)
            logged = max(waited, 1e-9)
        time.sleep(poll_s)


def release(conn: Conn) -> None:
    conn.execute("SELECT pg_advisory_unlock(hashtext(%s))", (KEY,))
    conn.commit()
