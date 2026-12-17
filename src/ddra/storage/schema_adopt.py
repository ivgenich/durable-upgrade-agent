"""Adopt a database built before numbered migrations: record the baseline as applied without running it again.

Releases before migrations ran the whole schema file at every start. Such a database has our tables but no
schema_migrations row. Adoption compares its tables with what the baseline builds: the baseline is run in a scratch
schema inside a savepoint that is rolled back, and the two layouts (columns, indexes, constraints) are compared.

- The same layout: the baseline is recorded as applied and nothing is run. No statement of it touches the data.
- A different layout (an older release that lacked a later column or index): the baseline is run, as that release's
  start-up would have run it (its statements are idempotent), and the layouts must then match.
- Still different (a table changed by hand): a hard error that lists the differences; nothing is recorded.
"""

import psycopg

from ddra.storage.db import Conn
from ddra.storage.migration_files import Migration

PROBE_SCHEMA = "ddra_adopt_probe"
MAX_LISTED = 20

Layout = frozenset[tuple[str, ...]]


class AdoptionError(RuntimeError):
    pass


def has_our_tables(conn: Conn, baseline: Migration) -> bool:
    """Does the current schema hold any table the baseline creates?"""
    tables, _ = _probe(conn, baseline)
    return bool(_describe(conn, _current_schema(conn), tables))


def adopt(conn: Conn, baseline: Migration) -> bool:
    """Run inside the caller's transaction. True if the baseline had to be run (an older layout), False if not."""
    tables, expected = _probe(conn, baseline)
    schema = _current_schema(conn)
    if _describe(conn, schema, tables) == expected:
        return False
    conn.execute(baseline.sql)
    diff = _differences(expected, _describe(conn, schema, tables))
    if diff:
        raise AdoptionError(
            "the database's tables differ from the baseline schema, so it cannot be adopted; nothing was recorded."
            " Differences (- expected, + found):\n" + "\n".join(diff)
        )
    return True


def _current_schema(conn: Conn) -> str:
    row = conn.execute("SELECT current_schema()").fetchone()
    if row is None or row[0] is None:
        raise AdoptionError("no current schema: check the database user's search_path")
    return str(row[0])


def _probe(conn: Conn, baseline: Migration) -> tuple[list[str], Layout]:
    """Build the baseline in a scratch schema, read its tables and layout, and roll all of it back."""
    with conn.transaction() as tx:
        conn.execute(f"CREATE SCHEMA {PROBE_SCHEMA}")
        conn.execute(f"SET LOCAL search_path TO {PROBE_SCHEMA}")
        conn.execute(baseline.sql)
        tables = _all_tables(conn, PROBE_SCHEMA)
        layout = _describe(conn, PROBE_SCHEMA, tables)
        raise psycopg.Rollback(tx)
    return tables, layout


def _all_tables(conn: Conn, schema: str) -> list[str]:
    rows = conn.execute("SELECT tablename FROM pg_tables WHERE schemaname = %s", (schema,)).fetchall()
    return [str(r[0]) for r in rows]


def _describe(conn: Conn, schema: str, tables: list[str]) -> Layout:
    """Columns, indexes and constraints of these tables in `schema`, with the schema name taken out."""
    columns = conn.execute(
        "SELECT 'column', table_name, column_name, data_type, is_nullable, coalesce(column_default, '')"
        " FROM information_schema.columns WHERE table_schema = %s AND table_name = ANY(%s)",
        (schema, tables),
    ).fetchall()
    indexes = conn.execute(
        "SELECT 'index', tablename, indexname, replace(indexdef, %s, '') FROM pg_indexes"
        " WHERE schemaname = %s AND tablename = ANY(%s)",
        (f"{schema}.", schema, tables),
    ).fetchall()
    constraints = conn.execute(
        "SELECT 'constraint', t.relname, c.conname, replace(pg_get_constraintdef(c.oid), %s, '')"
        " FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace"
        " WHERE n.nspname = %s AND t.relname = ANY(%s)",
        (f"{schema}.", schema, tables),
    ).fetchall()
    return frozenset(tuple(str(v) for v in row) for row in [*columns, *indexes, *constraints])


def _differences(expected: Layout, found: Layout) -> list[str]:
    lines = [f"- {' '.join(r)}" for r in sorted(expected - found)] + [
        f"+ {' '.join(r)}" for r in sorted(found - expected)
    ]
    if len(lines) > MAX_LISTED:
        return [*lines[:MAX_LISTED], f"... and {len(lines) - MAX_LISTED} more"]
    return lines
