from decimal import Decimal

import psycopg
import pytest

from ddra.storage.migrate import migrate
from tests.helpers import as_before_migrations

pytestmark = pytest.mark.integration
Conn = psycopg.Connection[tuple[object, ...]]


def _run(conn: Conn, run_id: str, *, terminal: bool = False) -> None:
    conn.execute(
        "INSERT INTO repair_runs (run_id, repo, pr_number, initial_head_sha, base_sha, state, terminal)"
        " VALUES (%s, 'o/r', 1, 'h', 'b', 'RECEIVED', %s)",
        (run_id, terminal),
    )


def test_migrate_again_changes_nothing(conn: Conn) -> None:
    assert migrate(conn).ran == []
    assert migrate(conn).ran == []


def test_one_active_run_per_pull_request(conn: Conn) -> None:
    _run(conn, "run-1")
    with pytest.raises(psycopg.errors.UniqueViolation):
        _run(conn, "run-2")


def test_new_run_allowed_after_the_old_one_ends(conn: Conn) -> None:
    _run(conn, "run-1", terminal=True)
    _run(conn, "run-2")


def test_duplicate_webhook_delivery_collapses(conn: Conn) -> None:
    sql = (
        "INSERT INTO webhook_inbox (delivery_id, event, repo, payload) VALUES ('d-1', 'pull_request', 'o/r', '{}')"
        " ON CONFLICT (delivery_id) DO NOTHING"
    )
    for _ in range(10):
        conn.execute(sql)
    assert conn.execute("SELECT count(*) FROM webhook_inbox").fetchone() == (1,)


def test_usage_rows_cannot_double_count_a_replayed_call(conn: Conn) -> None:
    _run(conn, "run-1")
    sql = (
        "INSERT INTO usage_records"
        " (call_key, request_id, run_id, model, input_tokens, output_tokens, usd, pricing_version)"
        " VALUES ('run-1:1:1', 'req-1', 'run-1', 'm', 10, 5, 0.01, 'p') ON CONFLICT (call_key, request_id) DO NOTHING"
    )
    conn.execute(sql)
    conn.execute(sql)
    assert conn.execute("SELECT count(*), sum(usd) FROM usage_records").fetchone() == (1, Decimal("0.010000"))


def test_ledger_rejects_unknown_status(conn: Conn) -> None:
    _run(conn, "run-1")
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute(
            "INSERT INTO action_ledger (op_key, run_id, kind, status, repo)"
            " VALUES ('k', 'run-1', 'COMMIT', 'DONE', 'o/r')"
        )


def test_the_unused_patch_hash_column_is_dropped_even_from_an_old_layout(conn: Conn) -> None:
    conn.execute("ALTER TABLE repair_runs ADD COLUMN IF NOT EXISTS patch_sha256 text")  # the layout before
    as_before_migrations(conn)  # a database from before numbered migrations
    conn.commit()
    assert migrate(conn).adopted_ran_baseline
    cols = conn.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_name = 'repair_runs'"
    ).fetchall()
    assert ("patch_sha256",) not in cols
