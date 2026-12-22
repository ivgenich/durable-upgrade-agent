"""The connection that holds a session advisory lock for the life of a process (the instance lock, an executor slot),
or of one status-check pass.

A lost connection must be noticed on both ends, because Postgres keeps the lock until it drops the backend:
- Client side: TCP keepalives notice a dead path on an idle socket in about a minute (30 s idle, then 3 probes
  10 s apart). tcp_user_timeout (60 s) also ends a send that is never acknowledged; libpq has it on Linux only and
  ignores it elsewhere, so the instance-lock watch also bounds each check by time (app/instance_lock.py).
- Server side: the same keepalive settings for this session, so Postgres drops the backend of a vanished client,
  and with it the lock, in about a minute instead of the OS default (often 2 hours).
- idle_session_timeout is set to 0 for this session: the connection is idle by design and must not be closed.

The connection must reach Postgres itself, or a session-mode pooler: a transaction-mode pooler (pgbouncer
pool_mode=transaction) hands the session to others between statements, so a session lock means nothing there.
PgBouncer refuses the `options` startup parameter unless it is in ignore_startup_parameters. Then the connect is
tried once more without it, and a warning says the server-side settings are off. Through any pooler or proxy they
would apply to the pooler's own connection anyway, not to the path from this process.
"""

import logging
from typing import Any

import psycopg

CONNECT_TIMEOUT_S = 10
log = logging.getLogger(__name__)
_warned: set[str] = set()  # application names the pooler warning was given for: the status check connects every pass
SERVER_OPTIONS = (
    "-c tcp_keepalives_idle=30 -c tcp_keepalives_interval=10 -c tcp_keepalives_count=3 -c idle_session_timeout=0"
)


def connect_for_lock(database_url: str, application_name: str) -> psycopg.Connection[Any]:
    try:
        return _connect(database_url, application_name, options=SERVER_OPTIONS)
    except psycopg.OperationalError as exc:
        if "startup parameter" not in str(exc).lower():
            raise
    if application_name not in _warned:
        _warned.add(application_name)
        log.warning(
            "the database refused the `options` startup parameter (a pooler such as PgBouncer?); connecting without "
            "it, so server-side keepalives and idle_session_timeout=0 are off for this lock connection"
        )
    return _connect(database_url, application_name, options=None)


def _connect(database_url: str, application_name: str, *, options: str | None) -> psycopg.Connection[Any]:
    extra: dict[str, Any] = {} if options is None else {"options": options}
    return psycopg.connect(
        database_url,
        autocommit=True,
        connect_timeout=CONNECT_TIMEOUT_S,
        application_name=application_name,
        keepalives=1,
        keepalives_idle=30,
        keepalives_interval=10,
        keepalives_count=3,
        tcp_user_timeout=60000,
        **extra,
    )
