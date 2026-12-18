"""usage_records holds one row per PAID call: keyed by (call_key, request_id), summed per run."""

import pytest

from ddra.agent.provider import Turn, Usage
from ddra.storage.db import Conn
from ddra.storage.migrate import migrate
from ddra.workflows.usage import record_usage, run_spent_usd
from tests.helpers import as_before_migrations

pytestmark = pytest.mark.integration
TURN = Turn("end_turn", [], usage=Usage(10, 5), model="claude-sonnet-5-5")


def _seed_run(conn: Conn, run_id: str = "run-1") -> None:
    conn.execute(
        "INSERT INTO repair_runs (run_id, repo, pr_number, initial_head_sha, base_sha, state)"
        " VALUES (%s, 'o/r', 1, 'h', 'b', 'REPAIRING')",
        (run_id,),
    )


def _record(conn: Conn, request_id: str, usd: float, call_key: str = "run-1:1:1") -> None:
    record_usage(
        conn, call_key=call_key, request_id=request_id, run_id="run-1", turn=TURN, usd=usd, pricing_version="p"
    )


def test_the_same_paid_call_written_twice_is_one_row(conn: Conn) -> None:
    _seed_run(conn)
    _record(conn, "req_a", 0.01)
    _record(conn, "req_a", 0.01)
    assert conn.execute("SELECT count(*) FROM usage_records").fetchone() == (1,)


def test_a_turn_paid_again_after_a_crash_counts_twice(conn: Conn) -> None:
    _seed_run(conn)
    _record(conn, "req_a", 0.25)  # committed, then the process died before DBOS recorded the step
    _record(conn, "req_b", 0.25)  # the recovered step paid for the same turn again
    _record(conn, "req_c", 0.5, call_key="run-1:1:2")
    assert run_spent_usd(conn, "run-1") == pytest.approx(1.0)
    assert run_spent_usd(conn, "no-such-run") == 0.0


def test_schema_migrates_the_first_usage_layout(conn: Conn) -> None:
    _seed_run(conn)
    conn.execute("DROP TABLE usage_records")
    conn.execute(
        "CREATE TABLE usage_records (call_key text PRIMARY KEY, run_id text NOT NULL REFERENCES repair_runs (run_id),"
        " model text NOT NULL, input_tokens integer NOT NULL, output_tokens integer NOT NULL,"
        " cache_read integer NOT NULL DEFAULT 0, cache_write integer NOT NULL DEFAULT 0,"
        " usd numeric(12, 6) NOT NULL, pricing_version text NOT NULL, request_id text,"
        " created_at timestamptz NOT NULL DEFAULT now())"
    )
    conn.execute(
        "INSERT INTO usage_records (call_key, run_id, model, input_tokens, output_tokens, usd, pricing_version)"
        " VALUES ('run-1:1:1', 'run-1', 'm', 1, 1, 0.1, 'p')"
    )
    as_before_migrations(conn)  # a database from before numbered migrations
    conn.commit()
    assert migrate(conn).adopted_ran_baseline  # the older layout: adoption runs the idempotent baseline
    assert migrate(conn).ran == []
    _record(conn, "req_b", 0.1)  # the same call_key, a new paid call: allowed now
    rows = conn.execute("SELECT call_key, request_id FROM usage_records ORDER BY request_id").fetchall()
    assert rows == [("run-1:1:1", "legacy:run-1:1:1"), ("run-1:1:1", "req_b")]
