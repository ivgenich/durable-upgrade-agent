"""Read the alert checks' summary from the database within a time limit, for `ddra-alert check` and
`ddra-mac alert`.

A database that accepts the connection and then does not answer (a hung server, a lock held for hours, a full
disk) must not hold the pass until systemd stops it with nothing sent. So each read here has these bounds: the
connect (CONNECT_S), a lock wait (LOCK_S, lock_timeout), each statement (STATEMENT_S, statement_timeout), and the
whole read (LIMIT_S, a thread joined with a timeout: it also covers a server that stops answering at the socket
level, which the server-side timeouts cannot). A read that runs past a bound is one alert, "database did not
answer". STATEMENT_S is generous: report.stuck_runs is slow on a large dbos.operation_outputs (about 10 s at 2M rows
and 20 active runs, its starts_with subquery cannot use an index), and must not read as a timeout.

`ddra-mac report`, `notify` and `status` read with `bounded=False`: the connect bound only, so a slow database gives
a slow answer, not a false "did not answer".
"""

import threading
from collections.abc import Callable

import psycopg
import psycopg.errors

from ddra.mac import alerts, report
from ddra.mac.alerts import Alert
from ddra.storage.db import Conn, connect
from ddra.storage.db_errors import is_connection_loss

CONNECT_S = 10
LOCK_S = 10  # under STATEMENT_S, so a held lock is told apart (LockNotAvailable) from a slow query
STATEMENT_S = 25
LIMIT_S = 30.0  # inside ddra-alert's PASS_BUDGET_S (90 s), with time left for /healthz and the sends
TIMEOUTS = (psycopg.errors.QueryCanceled, psycopg.errors.LockNotAvailable)

Gather = Callable[[Conn], report.Summary]


class ReadTimeoutError(Exception):
    """The whole read ran past LIMIT_S."""


def summary(
    database_url: str,
    daily_cap_usd: float | None,
    *,
    connect_s: int | None = None,
    statement_s: float | None = None,
    limit_s: float | None = None,
    gather: Gather | None = None,
    bounded: bool = True,
) -> report.Summary:
    """The summary; raises psycopg.Error, or ReadTimeoutError past `limit_s`. The bounds default to the module's
    (read at each call). The thread left behind on a timeout is a daemon: it ends with the process."""
    run = gather or (lambda conn: report.gather(conn, daily_cap_usd=daily_cap_usd))
    connect_s = CONNECT_S if connect_s is None else connect_s
    limit_s = LIMIT_S if limit_s is None else limit_s
    ms = str(int((STATEMENT_S if statement_s is None else statement_s) * 1000))
    lock_ms = str(min(int(LOCK_S * 1000), int(ms)))
    if not bounded:
        with connect(database_url, connect_timeout=connect_s) as conn:
            return run(conn)
    box: list[report.Summary | BaseException] = []

    def read() -> None:
        try:
            with connect(database_url, connect_timeout=connect_s) as conn:
                conn.execute(
                    "SELECT set_config('statement_timeout', %s, false), set_config('lock_timeout', %s, false)",
                    (ms, lock_ms),
                )
                box.append(run(conn))
        except BaseException as exc:  # handed to the caller's thread
            box.append(exc)

    worker = threading.Thread(target=read, name="ddra-alert-db", daemon=True)
    worker.start()
    worker.join(limit_s)
    if not box:
        raise ReadTimeoutError(f"no answer within {limit_s:.0f} s")
    if isinstance(box[0], BaseException):
        raise box[0]
    return box[0]


SLOW = (ReadTimeoutError, *TIMEOUTS)  # "did not answer in time", not "not reachable"


def summary_or_alert(read: Callable[[], report.Summary], *, restart: str) -> tuple[report.Summary | None, Alert | None]:
    """`read()` (`summary` with its arguments), or None and the one alert that says why the database cannot be
    read. `restart`: how to start the service again on this platform."""
    try:
        return read(), None
    except SLOW as exc:
        return None, alerts.database_slow(type(exc).__name__, restart=restart)
    except psycopg.Error as exc:
        return None, alerts.database_down(type(exc).__name__, lost=is_connection_loss(exc), restart=restart)
