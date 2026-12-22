"""What a database holds, to compare before and after an upgrade: every row of every table, and the layout."""

from collections import Counter

import psycopg
from psycopg import sql

from ddra.storage import schema_layout

Table = tuple[str, str]  # schema, name
Part = tuple[str, str, str]  # kind (index, column, constraint, ...), table, name
OURS = "public"
DBOS = "dbos"
SHOWN_ROWS, SHOWN_CHARS = 3, 400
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


def changed_rows(before: dict[Table, Counter[str]], after: dict[Table, Counter[str]]) -> str:
    """ "" when equal; else the tables that differ, with a few rows of ddra's own ones. Safe to print: the seed made
    every row, and none holds a URL or a key. DBOS's rows are only counted."""
    lines: list[str] = []
    for table in (t for t in before if before[t] != after[t]):
        gone, new = before[table] - after[table], after[table] - before[table]
        lines.append(f"{'.'.join(table)}: {gone.total()} rows lost, {new.total()} new")
        if table[0] == OURS:
            lines += [f"  - {row[:SHOWN_CHARS]}" for row in sorted(gone)[:SHOWN_ROWS]]
            lines += [f"  + {row[:SHOWN_CHARS]}" for row in sorted(new)[:SHOWN_ROWS]]
    return "\n".join(lines)


def layout(url: str, schema: str = OURS) -> schema_layout.Layout:
    """The schema's tables, columns, indexes, constraints, triggers and sequences (column order left out)."""
    tables = [table for found, table in columns(url) if found == schema]
    with psycopg.connect(url) as conn:
        return schema_layout.describe(conn, schema, tables)


def gone(before: schema_layout.Layout, after: schema_layout.Layout) -> set[Part]:
    """What an upgrade dropped or redefined: (kind, table, name) of each part that is not there as it was."""
    return {(row[0], row[1], "" if row[0] == "table" else row[2]) for row in before - after}
