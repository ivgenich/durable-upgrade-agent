"""Upgrade from the schema main built before numbered migrations: the baseline is adopted and every row is kept.

schema_before_migrations.sql is src/ddra/storage/schema.sql as it was on origin/main (fb7cdc5), applied the way
main's apply_schema applied it: the whole file in one transaction.
"""

import io
from pathlib import Path

import psycopg
import pytest

from ddra.admin.cli import main
from ddra.storage.migrate import applied, migrate
from ddra.storage.migration_files import load

pytestmark = pytest.mark.integration
MAIN_SCHEMA = (Path(__file__).parent / "schema_before_migrations.sql").read_text()
TABLES = (
    "repair_runs",
    "action_ledger",
    "usage_records",
    "call_intents",
    "spend_reservations",
    "audit_events",
    "evidence",
    "webhook_inbox",
    "service_heartbeat",
)
Conn = psycopg.Connection[tuple[object, ...]]
BASELINE = load()[:1]  # adoption is about the baseline; the later files run after it
LATER = [m.version for m in load()[1:]]


def _build_like_main(conn: Conn) -> None:
    with conn.transaction():
        conn.execute(MAIN_SCHEMA)


def _seed(conn: Conn) -> None:
    with conn.transaction():
        for run_id, terminal in (("run-done", True), ("run-live", False)):
            conn.execute(
                "INSERT INTO repair_runs (run_id, repo, pr_number, initial_head_sha, base_sha, state, terminal)"
                " VALUES (%s, 'o/r', %s, 'h', 'b', 'RECEIVED', %s)",
                (run_id, 1 if terminal else 2, terminal),
            )
        conn.execute(
            "INSERT INTO action_ledger (op_key, run_id, kind, status, repo, branch, parent_sha)"
            " VALUES ('op-1', 'run-live', 'COMMIT', 'INTENT', 'o/r', 'dep-bump', 'p')"
        )
        conn.execute(
            "INSERT INTO usage_records (call_key, request_id, run_id, model, input_tokens, output_tokens, usd,"
            " pricing_version) VALUES ('run-live:1:1', 'req-1', 'run-live', 'm', 10, 5, 0.01, 'p')"
        )
        conn.execute("INSERT INTO call_intents (call_key, run_id, usd) VALUES ('run-live:1:2', 'run-live', 0.5)")
        conn.execute("INSERT INTO spend_reservations (call_key, run_id, usd) VALUES ('run-live:1:2', 'run-live', 0.5)")
        conn.execute("INSERT INTO audit_events (run_id, kind, data) VALUES ('run-done', 'state', '{\"to\": \"x\"}')")
        conn.execute(
            "INSERT INTO evidence (run_id, kind, sha256, content, label)"
            " VALUES ('run-done', 'patch', 'abc', '{\"diff\": \"\"}', 'patched')"
        )
        conn.execute(
            "INSERT INTO webhook_inbox (delivery_id, event, repo, pr_number, payload)"
            " VALUES ('d-1', 'pull_request', 'o/r', 2, '{}')"
        )
        conn.execute("INSERT INTO service_heartbeat (name, pid, version, ingest) VALUES ('serve', 1, 'v', 'webhook')")


def _snapshot(conn: Conn) -> dict[str, list[tuple[object, ...]]]:
    with conn.transaction():
        return {t: conn.execute(f"SELECT * FROM {t} ORDER BY 1").fetchall() for t in TABLES}  # noqa: S608


def test_a_database_built_by_main_is_adopted_and_its_rows_kept(blank_db: str) -> None:
    with psycopg.connect(blank_db) as conn:
        _build_like_main(conn)
        _seed(conn)
        before = _snapshot(conn)
        out = migrate(conn, BASELINE)
        assert out.adopted == 1
        assert not out.adopted_ran_baseline  # today's layout: recorded, the baseline's statements not run
        assert out.ran == []
        baseline = load()[0]
        assert applied(conn) == {1: ("baseline", baseline.sha256)}
        assert _snapshot(conn) == before
        conn.commit()
        assert migrate(conn, BASELINE).adopted is None  # the next start finds it recorded


def test_the_later_migrations_run_after_adoption_and_keep_every_row(blank_db: str) -> None:
    """0002 and 0003 add columns and indexes: every row and value main's database had is still there, and every
    older run is not waiting (it starts or resumes as before)."""
    with psycopg.connect(blank_db) as conn:
        _build_like_main(conn)
        _seed(conn)
        before = _snapshot(conn)
        out = migrate(conn)
        assert (out.adopted, out.ran) == (1, LATER)
        conn.commit()
        with conn.transaction():
            runs = conn.execute("SELECT run_id, account_id, waiting FROM repair_runs ORDER BY 1").fetchall()
        assert runs == [("run-done", None, False), ("run-live", None, False)]  # no account known for older runs
        conn.execute("ALTER TABLE repair_runs DROP COLUMN account_id")  # compare what main had
        conn.execute("ALTER TABLE repair_runs DROP COLUMN waiting")
        assert _snapshot(conn) == before
        conn.rollback()


def test_a_fresh_database_gets_every_migration(blank_db: str) -> None:
    with psycopg.connect(blank_db) as conn:
        out = migrate(conn)
        assert (out.ran, out.adopted) == ([1, *LATER], None)
        _seed(conn)  # every table the old schema had is there, with the same columns
        assert migrate(conn).ran == []


def test_a_fresh_database_has_the_same_layout_main_built(blank_db: str) -> None:
    """The baseline is today's schema: a fresh database and main's database describe the same."""
    with psycopg.connect(blank_db) as fresh:
        migrate(fresh, BASELINE)
        fresh.execute("DROP TABLE schema_migrations")
        fresh.commit()
        out = migrate(fresh, BASELINE)  # adoption compares the layout with what the baseline builds
        assert (out.adopted, out.adopted_ran_baseline) == (1, False)


def test_ddra_admin_migrate_adopts_and_lists_the_versions(blank_db: str) -> None:
    with psycopg.connect(blank_db) as conn:
        _build_like_main(conn)
    out = io.StringIO()
    assert main(["--database-url", blank_db, "migrate"], out=out) == 0
    assert out.getvalue() == "".join(f"{m.version:04d}_{m.name}  sha256 {m.sha256}\n" for m in load())
