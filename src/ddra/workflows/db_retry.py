"""The database block of a step, run again across a lost connection (a Postgres restart, a dropped session).

Without this, a connection lost inside a step escapes it, DBOS records that error as the step's result, and the run
ends FAILED: a replay re-raises the recorded error, so restarting the service cannot undo it. `with_db` instead
opens a connection, runs the block, commits, and on a lost connection (storage/db_errors.py) waits and runs the
whole block again on a new connection. Any other error is raised as before: a wrong password or a full disk fails
at once.

A block given to `with_db` must be safe to run twice, because a commit whose answer was lost may have landed: every
block it wraps is an idempotent read, upsert, or state change (see each step).

If the database stays away past `wait_s`, the process exits through core/hard_exit (os._exit, counted by the crash
guard) instead of raising: the step is then never recorded, and recovery runs it again once the service is back.
With `wait_s=None` it waits with no limit: for a block that follows a paid model call, where an exit would make the
replay pay again (a Postgres restart still ends the process through the executor-slot watch, dbos_setup.py).
"""

import logging
import time
from collections.abc import Callable

import psycopg

from ddra.core import hard_exit
from ddra.storage.db import Conn, connect
from ddra.storage.db_errors import is_connection_loss

WAIT_S = 120.0  # longer than the slot watch's interval: a real Postgres restart normally ends the process first
CONNECT_TIMEOUT_S = 10  # one connect attempt; without it a black-holed path can hang for over a minute
FIRST_DELAY_S = 0.5
MAX_DELAY_S = 10.0

log = logging.getLogger(__name__)


def with_db[R](
    database_url: str,
    block: Callable[[Conn], R],
    *,
    wait_s: float | None = WAIT_S,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    die: Callable[[str], None] = hard_exit.die,
) -> R:
    deadline = None if wait_s is None else clock() + wait_s
    delay = FIRST_DELAY_S
    while True:
        try:
            with connect(database_url, connect_timeout=CONNECT_TIMEOUT_S) as conn:
                out = block(conn)
                conn.commit()
                return out
        except psycopg.Error as exc:
            if not is_connection_loss(exc):
                raise
            if deadline is not None and clock() + delay > deadline:
                die(
                    f"database unreachable for over {wait_s:.0f} s inside a step ({type(exc).__name__}); exiting so "
                    "the step is not recorded and is run again after the restart"
                )
                raise  # only when `die` returned (tests)
            log.warning("database connection lost (%s); trying again in %.1f s", type(exc).__name__, delay)
            sleep(delay)
            delay = min(delay * 2, MAX_DELAY_S)
