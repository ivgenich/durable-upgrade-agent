"""At start, wait for Postgres while it is only down; fail at once on a configuration error.

launchd restarts a failed service at most once a minute, and the crash guard stops it after 5 fast failures in 30
minutes. Without this wait, a Postgres outage longer than a few minutes would stop the service for good. A lost
connection (storage/db_errors.py: refused, dropped, starting up) is waited out here with no time limit, logging
each try; the 5-minute alert agent reports the database as not reachable meanwhile. A wrong password, a missing
database or role, or an unknown host raises at once, so a bad setting still trips the crash guard.
"""

import logging
import time
from collections.abc import Callable

import psycopg

from ddra.storage.db import connect
from ddra.storage.db_errors import is_connection_loss

CONNECT_TIMEOUT_S = 10
FIRST_DELAY_S = 1.0
MAX_DELAY_S = 30.0

log = logging.getLogger(__name__)


def wait_for_postgres(database_url: str, *, sleep: Callable[[float], None] = time.sleep) -> int:
    """Returns how many tries failed before Postgres answered."""
    delay, failed = FIRST_DELAY_S, 0
    while True:
        try:
            with connect(database_url, connect_timeout=CONNECT_TIMEOUT_S) as conn:
                conn.execute("SELECT 1")
            if failed:
                log.warning("Postgres is reachable again after %d tries", failed)
            return failed
        except psycopg.Error as exc:
            if not is_connection_loss(exc):
                raise
            failed += 1
            log.warning("waiting for Postgres (%s); next try in %.0f s", type(exc).__name__, delay)
            sleep(delay)
            delay = min(delay * 2, MAX_DELAY_S)
