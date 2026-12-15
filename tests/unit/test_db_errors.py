"""The lost-connection classifier, on the messages psycopg 3.3 really gives (copied from real failed connects
against Postgres 19). The live versions of these cases run in tests/integration/test_db_outage.py."""

import psycopg
import pytest

from ddra.storage.db_errors import is_connection_loss

AT = 'connection failed: connection to server at "127.0.0.1", port 55432 failed: '


@pytest.mark.parametrize(
    "message",
    [
        'connection failed: connection to server on socket "/tmp/.s.PGSQL.5432" failed: No such file or directory',
        AT + 'FATAL:  password authentication failed for user "postgres"',
        AT + 'FATAL:  database "nosuchdb" does not exist',
        AT + 'FATAL:  role "nobody" does not exist',
        AT + 'FATAL:  permission denied for database "ddra"',
        AT + 'FATAL:  no pg_hba.conf entry for host "10.0.0.2"',
        "failed to resolve host 'nonexistent.invalid': [Errno 8] nodename nor servname provided, or not known",
        "something nobody has seen before",
    ],
)
def test_configuration_and_unknown_errors_are_final(message: str) -> None:
    assert not is_connection_loss(psycopg.OperationalError(message))


@pytest.mark.parametrize(
    "message",
    [
        AT + "Connection refused\n\tIs the server running on that host and accepting TCP/IP connections?",
        "consuming input failed: server closed the connection unexpectedly\n\tThis probably means the server ...",
        "the connection is closed",
        "the connection is lost",
        AT + "FATAL:  the database system is starting up",
        AT + "FATAL:  the database system is shutting down",
        AT + "FATAL:  the database system is in recovery mode",
        AT + "FATAL:  the database system is not yet accepting connections",
    ],
)
def test_a_lost_connection_is_transient(message: str) -> None:
    assert is_connection_loss(psycopg.OperationalError(message))


def test_a_connect_timeout_is_transient() -> None:
    assert is_connection_loss(psycopg.errors.ConnectionTimeout("connection timeout expired"))


@pytest.mark.parametrize("code", ["57P01", "57P02", "57P03", "08006", "08001"])
def test_shutdown_and_connection_sqlstates_are_transient(code: str) -> None:
    assert is_connection_loss(psycopg.errors.lookup(code)("x"))


@pytest.mark.parametrize("code", ["53100", "53200", "53300", "53400", "28P01", "3D000", "42P01"])
def test_class_53_and_real_errors_are_final(code: str) -> None:
    assert not is_connection_loss(psycopg.errors.lookup(code)("x"))


def test_an_admin_shutdown_error_is_transient() -> None:
    assert is_connection_loss(psycopg.errors.AdminShutdown("terminating connection due to administrator command"))


def test_other_errors_are_final() -> None:
    assert not is_connection_loss(psycopg.errors.UniqueViolation("duplicate key"))
    assert not is_connection_loss(RuntimeError("the connection is closed"))
