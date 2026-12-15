"""Is a Postgres error a lost connection (wait and try again) or a real error (fail now)?

Classified by what happened, never by a missing SQLSTATE: psycopg 3 reports every refusal at connect time with no
SQLSTATE, a wrong password and a missing database included. So a connect-time error is read from its message:
a configuration error (authentication, a missing database or role, no pg_hba entry, an unknown host) is final and
fails at once, so a bad DDRA_DATABASE_URL still trips the crash guard; a refused or dropped connection, a timeout,
or a server that is starting up, shutting down or in recovery is a lost connection. A missing Unix socket
("No such file or directory") is final: it is not told apart from a wrong socket path in the URL.

With a SQLSTATE: class 08 (connection exception) and 57P01/57P02/57P03 (the server shut the session down, or cannot
take one yet) are a lost connection. Class 53 (disk full, out of memory, too many connections) is not: it lasts, and
waiting on it would only hide it. Anything not named here is a real error.
"""

import psycopg

LOST_SQLSTATES = frozenset({"57P01", "57P02", "57P03"})  # admin shutdown, crash shutdown, cannot connect now

# Read from the message only when the error has no SQLSTATE (lower case).
CONFIG_PHRASES = (
    "authentication failed",
    "does not exist",  # database or role
    "permission denied",
    "no pg_hba.conf entry",
    "failed to resolve host",
    "invalid dsn",
    "invalid connection option",
)
LOST_PHRASES = (
    "connection refused",
    "could not connect to server",
    "server closed the connection unexpectedly",
    "the connection is closed",
    "the connection is lost",
    "connection timeout expired",
    "timeout expired",
    "connection reset by peer",
    "broken pipe",
    "could not receive data from server",
    "could not send data to server",
    "ssl syscall error",
    "eof detected",
    "no connection to the server",
    "the database system is starting up",
    "the database system is shutting down",
    "the database system is not yet accepting connections",
    "the database system is in recovery mode",
    "terminating connection due to administrator command",
)


def is_connection_loss(exc: BaseException) -> bool:
    if not isinstance(exc, psycopg.OperationalError):
        return False
    sqlstate = exc.sqlstate
    if sqlstate is not None:
        return sqlstate.startswith("08") or sqlstate in LOST_SQLSTATES
    if isinstance(exc, psycopg.errors.ConnectionTimeout):
        return True
    message = str(exc).lower()
    if any(p in message for p in CONFIG_PHRASES):
        return False
    return any(p in message for p in LOST_PHRASES)
