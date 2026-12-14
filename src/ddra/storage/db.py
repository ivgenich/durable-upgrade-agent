"""Postgres access: one connection helper and the idempotent schema apply."""

from importlib.resources import files

import psycopg

SCHEMA_SQL = files("ddra.storage").joinpath("schema.sql").read_text()
Conn = psycopg.Connection[tuple[object, ...]]  # every table module takes one of these


def connect(database_url: str) -> Conn:
    return psycopg.connect(database_url, autocommit=False)


def apply_schema(conn: Conn) -> None:
    with conn.transaction():
        conn.execute(SCHEMA_SQL)
