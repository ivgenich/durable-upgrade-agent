"""What adoption compares (storage/schema_adopt.py): a description of some tables, read from the Postgres catalog.

Per table: its kind and persistence, and whether row-level security is on or forced. Per column: the full type with
its length or precision (format_type), the collation, NOT NULL, the default, identity and generated. Every index
(its full definition), every constraint, every trigger that is not internal, and the parameters of each sequence
the table owns (a bigserial's). Column order is not compared: an older layout dropped a column, which leaves a gap.
The schema name is taken out of every definition, plain and quoted, so a scratch schema and the live one compare
equal.
"""

from ddra.storage.db import Conn

Layout = frozenset[tuple[str, ...]]
MAX_LISTED = 20

_TABLES = """
SELECT 'table', c.relname, c.relkind::text, c.relpersistence::text,
       'rls=' || c.relrowsecurity::text, 'force_rls=' || c.relforcerowsecurity::text
FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = %(schema)s AND c.relname = ANY(%(tables)s)
"""

_COLUMNS = """
SELECT 'column', c.relname, a.attname, format_type(a.atttypid, a.atttypmod),
       'collate=' || coalesce(co.collname, ''), 'not_null=' || a.attnotnull::text,
       'default=' || coalesce(
           replace(replace(pg_get_expr(d.adbin, d.adrelid), quote_ident(%(schema)s) || '.', ''), %(prefix)s, ''), ''),
       'identity=' || a.attidentity::text, 'generated=' || a.attgenerated::text
FROM pg_attribute a
JOIN pg_class c ON c.oid = a.attrelid JOIN pg_namespace n ON n.oid = c.relnamespace
LEFT JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum
LEFT JOIN pg_collation co ON co.oid = a.attcollation
WHERE n.nspname = %(schema)s AND c.relname = ANY(%(tables)s) AND a.attnum > 0 AND NOT a.attisdropped
"""

_INDEXES = """
SELECT 'index', tablename, indexname,
       replace(replace(indexdef, quote_ident(%(schema)s) || '.', ''), %(prefix)s, '')
FROM pg_indexes
WHERE schemaname = %(schema)s AND tablename = ANY(%(tables)s)
"""

_CONSTRAINTS = """
SELECT 'constraint', t.relname, c.conname,
       replace(replace(pg_get_constraintdef(c.oid), quote_ident(%(schema)s) || '.', ''), %(prefix)s, '')
FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace
WHERE n.nspname = %(schema)s AND t.relname = ANY(%(tables)s)
"""

_TRIGGERS = """
SELECT 'trigger', t.relname, g.tgname,
       replace(replace(pg_get_triggerdef(g.oid), quote_ident(%(schema)s) || '.', ''), %(prefix)s, ''), g.tgenabled::text
FROM pg_trigger g JOIN pg_class t ON t.oid = g.tgrelid JOIN pg_namespace n ON n.oid = t.relnamespace
WHERE n.nspname = %(schema)s AND t.relname = ANY(%(tables)s) AND NOT g.tgisinternal
"""

_SEQUENCES = """
SELECT 'sequence', t.relname, s.relname, format_type(q.seqtypid, NULL), q.seqstart::text, q.seqincrement::text,
       q.seqmin::text, q.seqmax::text, q.seqcache::text, q.seqcycle::text
FROM pg_depend d
JOIN pg_class s ON s.oid = d.objid AND s.relkind = 'S'
JOIN pg_sequence q ON q.seqrelid = s.oid
JOIN pg_class t ON t.oid = d.refobjid JOIN pg_namespace n ON n.oid = t.relnamespace
WHERE d.classid = 'pg_class'::regclass AND d.refclassid = 'pg_class'::regclass AND d.deptype IN ('a', 'i')
  AND n.nspname = %(schema)s AND t.relname = ANY(%(tables)s)
"""


def describe(conn: Conn, schema: str, tables: list[str]) -> Layout:
    args = {"schema": schema, "tables": tables, "prefix": f"{schema}."}
    rows: list[tuple[object, ...]] = []
    for query in (_TABLES, _COLUMNS, _INDEXES, _CONSTRAINTS, _TRIGGERS, _SEQUENCES):
        rows += conn.execute(query, args).fetchall()
    return frozenset(tuple(str(v) for v in row) for row in rows)


def differences(expected: Layout, found: Layout) -> list[str]:
    lines = [f"- {' '.join(r)}" for r in sorted(expected - found)]
    lines += [f"+ {' '.join(r)}" for r in sorted(found - expected)]
    if len(lines) > MAX_LISTED:
        return [*lines[:MAX_LISTED], f"... and {len(lines) - MAX_LISTED} more"]
    return lines
