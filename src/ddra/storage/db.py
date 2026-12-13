"""Postgres access: one connection helper and the idempotent schema apply."""

from importlib.resources import files

import psycopg

SCHEMA_SQL = files("ddra.storage").joinpath("schema.sql").read_text()


def connect(database_url: str) -> psycopg.Connection[tuple[object, ...]]:
    return psycopg.connect(database_url, autocommit=False)


def apply_schema(conn: psycopg.Connection[tuple[object, ...]]) -> None:
    with conn.transaction():
        conn.execute(SCHEMA_SQL)
