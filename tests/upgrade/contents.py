"""What a database holds, to compare before and after an upgrade: every row of every table, and the layout."""

from collections import Counter

import psycopg
from psycopg import sql

from ddra.storage import schema_layout

Table = tuple[str, str]  # schema, name
OURS = "public"
BOOKKEEPING: Table = (OURS, "schema_migrations")


def columns(url: str) -> dict[Table, list[str]]:
    """Every table of ddra and of DBOS with its columns, schema_migrations left out."""
    with psycopg.connect(url) as conn:
        rows = conn.execute(
            "SELECT c.table_schema, c.table_name, c.column_name FROM information_schema.columns c"
            " JOIN information_schema.tables t USING (table_schema, table_name)"
            " WHERE t.table_type = 'BASE TABLE' AND c.table_schema IN ('public', 'dbos')"
            " ORDER BY 1, 2, c.ordinal_position"
        ).fetchall()
    found: dict[Table, list[str]] = {}
    for schema, table, column in rows:
        found.setdefault((str(schema), str(table)), []).append(str(column))
    found.pop(BOOKKEEPING, None)
    return found


def rows(url: str, of: dict[Table, list[str]]) -> dict[Table, Counter[str]]:
    """Every row of these tables, these columns only: a later release's new columns are not compared."""
    found: dict[Table, Counter[str]] = {}
    with psycopg.connect(url) as conn:
        for (schema, table), names in of.items():
            query = sql.SQL("SELECT {} FROM {}").format(
                sql.SQL(", ").join(map(sql.Identifier, names)), sql.Identifier(schema, table)
            )
            found[schema, table] = Counter(repr(row) for row in conn.execute(query).fetchall())
    return found


def lost(before: dict[Table, list[str]], after: dict[Table, list[str]]) -> list[str]:
    """Tables and columns that were there before and are not now."""
    return [f"{s}.{t}.{c}" for (s, t), names in before.items() for c in names if c not in after.get((s, t), [])]


def layout(url: str) -> schema_layout.Layout:
    """ddra's own tables, columns, indexes, constraints, triggers and sequences (column order left out)."""
    tables = [table for schema, table in columns(url) if schema == OURS]
    with psycopg.connect(url) as conn:
        return schema_layout.describe(conn, OURS, tables)


def index_names(url: str) -> set[str]:
    return {row[2] for row in layout(url) if row[0] == "index"}
