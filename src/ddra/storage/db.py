"""Postgres access: one connection helper. The schema is applied by storage/migrate.py."""

import psycopg

Conn = psycopg.Connection[tuple[object, ...]]  # every table module takes one of these


def connect(database_url: str, *, connect_timeout: int | None = None) -> Conn:
    """`connect_timeout` (seconds) bounds one connect attempt; None leaves the URL's own setting (libpq: no limit)."""
    if connect_timeout is None:
        return psycopg.connect(database_url, autocommit=False)
    return psycopg.connect(database_url, autocommit=False, connect_timeout=connect_timeout)
