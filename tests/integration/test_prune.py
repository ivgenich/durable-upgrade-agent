"""`ddra-admin prune` on real Postgres and real DBOS tables: what goes, what is always kept, dry run by default.

Workflows are finished by running pr_run for a run id with no row (it ends at once), then DBOS is stopped and its
status rows are edited to stage an active workflow or a child: the only way to stage them (as in
test_workflow_health_dbos.py)."""

import io
from pathlib import Path

import pytest
from dbos import DBOS, SetWorkflowID

from ddra.admin.cli import main
from ddra.agent.mock_provider import MockProvider
from ddra.agent.pricing import PriceTable
from ddra.storage.db import Conn
from ddra.workflows import runtime
from ddra.workflows.dbos_setup import dbos_config
from ddra.workflows.pr_workflow import pr_run
from tests.helpers import PRICE_FILE, db_url

pytestmark = pytest.mark.integration
OLD = "100 days"


def _run(conn: Conn, run_id: str, pr: int, *, terminal: bool, age: str | None = OLD) -> None:
    conn.execute(
        "INSERT INTO repair_runs (run_id, repo, pr_number, initial_head_sha, base_sha, state, terminal, updated_at)"
        " VALUES (%s, 'o/r', %s, 'h', 'b', 'X', %s, now() - %s::interval)",
        (run_id, pr, terminal, age or "0 days"),
    )
    conn.execute("INSERT INTO audit_events (run_id, kind) VALUES (%s, 'state')", (run_id,))
    conn.execute("INSERT INTO evidence (run_id, kind, sha256, content) VALUES (%s, 'patch', 's', '{}')", (run_id,))
    conn.execute(
        "INSERT INTO action_ledger (op_key, run_id, kind, status, repo) VALUES (%s, %s, 'COMMIT', 'INTENT', 'o/r')",
        (f"op-{run_id}", run_id),
    )
    conn.execute(
        "INSERT INTO usage_records (call_key, request_id, run_id, model, input_tokens, output_tokens, usd,"
        " pricing_version) VALUES (%s, 'r', %s, 'm', 1, 1, 0.01, 'p')",
        (f"{run_id}:1:1", run_id),
    )
    conn.execute("INSERT INTO call_intents (call_key, run_id, usd) VALUES (%s, %s, 0.1)", (f"{run_id}:1:1", run_id))


@pytest.fixture
def url(conn: Conn) -> str:
    return db_url(conn)


@pytest.fixture
def staged(conn: Conn, url: str, tmp_path: Path) -> Conn:
    runtime.configure(runtime.Runtime(MockProvider([]), PriceTable.load(PRICE_FILE), url, work_dir=tmp_path / "runs"))
    DBOS(config=dbos_config(url, name="ddra-prune-test"))
    DBOS.launch()
    try:
        for wf in ("old-done", "old-wf-active", "old-child-active", "child-done", "child-active", "live", "recent"):
            with SetWorkflowID(wf):
                DBOS.start_workflow(pr_run, wf).get_result()  # no such run yet: ends at once
    finally:
        DBOS.destroy()
    _run(conn, "old-done", 1, terminal=True)
    _run(conn, "old-wf-active", 2, terminal=True)
    _run(conn, "old-child-active", 3, terminal=True)
    _run(conn, "old-no-workflow", 4, terminal=True)
    _run(conn, "live", 5, terminal=False)
    _run(conn, "recent", 6, terminal=True, age=None)
    conn.execute("UPDATE dbos.workflow_status SET parent_workflow_id = 'old-done' WHERE workflow_uuid = 'child-done'")
    conn.execute(
        "UPDATE dbos.workflow_status SET parent_workflow_id = 'old-child-active', status = 'PENDING'"
        " WHERE workflow_uuid = 'child-active'"
    )
    conn.execute("UPDATE dbos.workflow_status SET status = 'PENDING' WHERE workflow_uuid IN ('old-wf-active', 'live')")
    conn.execute(
        "INSERT INTO audit_events (run_id, kind, created_at) VALUES (NULL, 'inbox_dead', now() - %s::interval)", (OLD,)
    )
    conn.execute("INSERT INTO audit_events (run_id, kind) VALUES (NULL, 'inbox_dead')")
    for delivery, processed in (("d-old", f"now() - interval '{OLD}'"), ("d-new", "now()"), ("d-open", "NULL")):
        conn.execute(
            f"INSERT INTO webhook_inbox (delivery_id, event, repo, payload, received_at, processed_at)"  # noqa: S608
            f" VALUES (%s, 'pull_request', 'o/r', '{{}}', now() - interval '{OLD}', {processed})",
            (delivery,),
        )
    conn.commit()
    return conn


def _prune(url: str, *args: str) -> str:
    out = io.StringIO()
    assert main(["--database-url", url, "prune", *args], out=out) == 0
    return out.getvalue()


def _per_run(conn: Conn, table: str) -> dict[str, int]:
    rows = conn.execute(f"SELECT run_id, count(*) FROM {table} WHERE run_id IS NOT NULL GROUP BY run_id").fetchall()  # noqa: S608
    conn.commit()
    return {str(r): int(str(n)) for r, n in rows}


def _workflows(conn: Conn) -> set[str]:
    rows = conn.execute("SELECT workflow_uuid FROM dbos.workflow_status").fetchall()
    conn.commit()
    return {str(r[0]) for r in rows}


def test_dry_run_counts_and_deletes_nothing(staged: Conn, url: str) -> None:
    before = (_per_run(staged, "audit_events"), _per_run(staged, "evidence"), _workflows(staged))
    text = _prune(url)
    assert "runs ended before the retention: 4; held back, a DBOS workflow still active: 2" in text
    assert "would delete: DBOS workflows 1 (and 1 child workflows), audit_events 2, evidence 2," in text
    assert "audit_events with no run 1, processed webhook_inbox 1" in text
    assert "dry run: nothing deleted" in text
    assert (_per_run(staged, "audit_events"), _per_run(staged, "evidence"), _workflows(staged)) == before


def test_apply_deletes_only_ended_runs_whose_workflows_are_done(staged: Conn, url: str) -> None:
    ops_before = staged.execute("SELECT count(*) FROM dbos.operation_outputs WHERE workflow_uuid = 'old-done'")
    assert ops_before.fetchone() != (0,)
    text = _prune(url, "--apply")
    assert "deleted: DBOS workflows 1 (and 1 child workflows), audit_events 2, evidence 2," in text
    kept_runs = {"old-wf-active", "old-child-active", "live", "recent"}
    assert set(_per_run(staged, "audit_events")) == kept_runs
    assert set(_per_run(staged, "evidence")) == kept_runs
    assert _workflows(staged) == {"old-wf-active", "old-child-active", "child-active", "live", "recent"}
    assert staged.execute(
        "SELECT count(*) FROM dbos.operation_outputs WHERE workflow_uuid IN ('old-done', 'child-done')"
    ).fetchone() == (0,)
    every_run = {"old-done", "old-wf-active", "old-child-active", "old-no-workflow", "live", "recent"}
    for table in ("action_ledger", "usage_records", "call_intents"):
        assert set(_per_run(staged, table)) == every_run, table  # never pruned
    assert staged.execute("SELECT count(*) FROM repair_runs").fetchone() == (6,)
    inbox = staged.execute("SELECT delivery_id FROM webhook_inbox ORDER BY 1").fetchall()
    assert inbox == [("d-new",), ("d-open",)]
    assert staged.execute("SELECT count(*) FROM audit_events WHERE run_id IS NULL").fetchone() == (1,)
    staged.commit()
    again = _prune(url, "--apply")
    assert "deleted: DBOS workflows 0 (and 0 child workflows), audit_events 0, evidence 0," in again


def test_a_retention_under_the_minimum_is_refused(conn: Conn, url: str) -> None:
    out = io.StringIO()
    assert main(["--database-url", url, "prune", "--days", "3"], out=out) == 2
    assert "at least 7" in out.getvalue()


def test_without_dbos_tables_only_our_rows_are_counted(conn: Conn, url: str) -> None:
    _run(conn, "old-done", 1, terminal=True)
    conn.commit()
    text = _prune(url, "--apply")
    assert "audit_events 1, evidence 1," in text
    assert "no DBOS tables in this database" in text
