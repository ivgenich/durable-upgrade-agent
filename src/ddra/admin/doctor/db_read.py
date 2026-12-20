"""A read-only database connection: every transaction on it is read-only, so any write fails in Postgres itself."""

import psycopg

from ddra.storage.db import Conn, connect

CONNECT_TIMEOUT_S = 5


def open_read_only(url: str) -> Conn:
    """Connect, then `SET default_transaction_read_only = on` and commit it, so it holds for the session. A write
    (INSERT, UPDATE, DELETE, DDL) then fails with `cannot execute ... in a read-only transaction`."""
    conn = connect(url, connect_timeout=CONNECT_TIMEOUT_S)
    try:
        conn.execute("SET default_transaction_read_only = on")
        conn.commit()
    except psycopg.Error:
        conn.close()
        raise
    return conn


def one_line(exc: Exception) -> str:
    """The error on one line, without the URL (psycopg never puts the password in its message)."""
    if isinstance(exc, psycopg.Error) and exc.diag is not None and exc.diag.message_primary:
        return exc.diag.message_primary[:300]
    lines = str(exc).splitlines()
    return (lines[0] if lines else type(exc).__name__)[:300]
