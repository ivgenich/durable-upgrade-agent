"""`ddra-admin prune` on real Postgres and real DBOS tables: what goes, what is always kept, dry run by default.

Workflows are finished by running pr_run for a run id with no row (it ends at once), then DBOS is stopped and its
status rows are edited to stage an active workflow or a child: the only way to stage them (as in
test_workflow_health_dbos.py)."""

import io
import json
import os
from pathlib import Path
from typing import Any

import psycopg
import pytest
import sqlalchemy.exc
from dbos import DBOS, DBOSClient, SetWorkflowID
from psycopg.conninfo import make_conninfo

from ddra.admin import dbos_export, dbos_prune
from ddra.admin.cli import main
from ddra.agent.mock_provider import MockProvider
from ddra.agent.pricing import PriceTable
from ddra.core.tracing import Tracer
from ddra.storage import prune
from ddra.storage.db import Conn
from ddra.workflows import runtime
from ddra.workflows.dbos_setup import dbos_config
from ddra.workflows.notice_ids import notice_id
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
    conn.execute(
        "UPDATE dbos.workflow_status SET name = 'repair_round', parent_workflow_id = 'old-done'"
        " WHERE workflow_uuid = 'child-done'"
    )
    conn.execute(
        "UPDATE dbos.workflow_status SET name = 'repair_round', parent_workflow_id = 'old-child-active',"
        " status = 'PENDING'"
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


@pytest.fixture(autouse=True)
def trace_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The service's trace folder under a work folder of this test's own."""
    monkeypatch.setenv("DDRA_WORK_DIR", str(tmp_path / "work"))
    return tmp_path / "work" / "runs" / "traces"


def _prune(url: str, *args: str) -> str:
    out = io.StringIO()
    assert main(["--database-url", url, "prune", *args], out=out) == 0
    return out.getvalue()


def _per_run(conn: Conn, table: str) -> dict[str, int]:
    rows = conn.execute(f"SELECT run_id, count(*) FROM {table} WHERE run_id IS NOT NULL GROUP BY run_id").fetchall()  # noqa: S608
    conn.commit()
    return {str(r): int(str(n)) for r, n in rows}


def _steps(conn: Conn) -> int:
    row = conn.execute("SELECT count(*) FROM dbos.operation_outputs").fetchone()
    conn.commit()
    return int(str(row[0])) if row else 0


def _records(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text().split("\n")[:-1]]


def _clone(conn: Conn, src: str, new: str, parent: str | None) -> None:
    """Stage one more workflow: a copy of `src`'s status row under a new id and parent."""
    conn.execute("CREATE TEMP TABLE wf_copy ON COMMIT DROP AS SELECT * FROM dbos.workflow_status WHERE false")
    conn.execute("INSERT INTO wf_copy SELECT * FROM dbos.workflow_status WHERE workflow_uuid = %s", (src,))
    conn.execute("UPDATE wf_copy SET workflow_uuid = %s, parent_workflow_id = %s", (new, parent))
    conn.execute("INSERT INTO dbos.workflow_status SELECT * FROM wf_copy")
    conn.commit()


def _exported_workflows(path: Path) -> set[str]:
    return {x["row"]["workflow_id"] for x in _records(path) if x["table"] == "dbos_workflows"}


def _workflows(conn: Conn) -> set[str]:
    rows = conn.execute("SELECT workflow_uuid FROM dbos.workflow_status").fetchall()
    conn.commit()
    return {str(r[0]) for r in rows}


def test_dry_run_counts_and_deletes_nothing(staged: Conn, url: str) -> None:
    before = (_per_run(staged, "audit_events"), _per_run(staged, "evidence"), _workflows(staged))
    text = _prune(url)
    assert "runs ended before the retention: 4; held back, a DBOS workflow still active: 2" in text
    assert "would delete: processed webhook_inbox 1" in text
    assert (
        "kept, the audit trail: DBOS workflows 1 (and 1 child workflows), audit_events 2, evidence 2 and"
        " audit_events with no run 1"
    ) in text
    assert "dry run: nothing deleted" in text
    planned = _prune(url, "--export-audit", "/nonexistent/never-written.jsonl")
    assert "would delete: DBOS workflows 1 (and 1 child workflows), audit_events 2, evidence 2," in planned
    assert "audit_events with no run 1 (all in the export file), processed webhook_inbox 1" in planned
    assert (_per_run(staged, "audit_events"), _per_run(staged, "evidence"), _workflows(staged)) == before


def test_apply_without_an_export_keeps_the_audit_trail(staged: Conn, url: str) -> None:
    """DBOS workflows hold the model turns in their step outputs: without an export they stay, like audit rows."""
    before = (_per_run(staged, "audit_events"), _per_run(staged, "evidence"), _workflows(staged), _steps(staged))
    loose = staged.execute("SELECT count(*) FROM audit_events WHERE run_id IS NULL").fetchone()
    staged.commit()
    text = _prune(url, "--apply")
    assert "deleted: processed webhook_inbox 1" in text
    assert "DBOS workflows" not in text.split("deleted: ")[1].split("\n")[0]
    assert (
        "kept, the audit trail: DBOS workflows 1 (and 1 child workflows), audit_events 2, evidence 2 and"
        " audit_events with no run 1"
    ) in text
    after = (_per_run(staged, "audit_events"), _per_run(staged, "evidence"), _workflows(staged), _steps(staged))
    assert after == before
    assert staged.execute("SELECT count(*) FROM audit_events WHERE run_id IS NULL").fetchone() == loose
    assert staged.execute("SELECT delivery_id FROM webhook_inbox ORDER BY 1").fetchall() == [("d-new",), ("d-open",)]
    staged.commit()


def test_an_export_that_cannot_be_written_deletes_nothing(staged: Conn, url: str, tmp_path: Path) -> None:
    before = (_per_run(staged, "audit_events"), _per_run(staged, "evidence"), _workflows(staged))
    out = io.StringIO()
    code = main(["--database-url", url, "prune", "--apply", "--export-audit", str(tmp_path)], out=out)
    assert code == 1
    assert "audit export refused, nothing deleted" in out.getvalue()
    assert "is a directory" in out.getvalue()
    assert "Batches before it" not in out.getvalue()
    assert (_per_run(staged, "audit_events"), _per_run(staged, "evidence"), _workflows(staged)) == before


def test_apply_deletes_only_ended_runs_whose_workflows_are_done(staged: Conn, url: str, tmp_path: Path) -> None:
    ops_before = staged.execute("SELECT count(*) FROM dbos.operation_outputs WHERE workflow_uuid = 'old-done'")
    assert ops_before.fetchone() != (0,)
    export = tmp_path / "audit.jsonl"
    text = _prune(url, "--apply", "--export-audit", str(export))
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
    lines = _records(export)
    assert sorted(x["table"] for x in lines) == ["audit_events"] * 3 + ["dbos_workflows"] * 2 + ["evidence"] * 2
    assert {x["row"]["run_id"] for x in lines if x["row"].get("run_id")} == {"old-done", "old-no-workflow"}
    workflows = {x["row"]["workflow_id"]: x["row"] for x in lines if x["table"] == "dbos_workflows"}
    assert set(workflows) == {"old-done", "child-done"}
    assert workflows["child-done"]["parent_workflow_id"] == "old-done"
    assert workflows["old-done"]["status"] == "SUCCESS"
    assert workflows["old-done"]["input"] == {"args": ["old-done"], "kwargs": {}}
    assert workflows["old-done"]["steps"]  # the step outputs went into the file
    assert export.stat().st_mode & 0o777 == 0o600
    again = _prune(url, "--apply", "--export-audit", str(export))
    assert "deleted: DBOS workflows 0 (and 0 child workflows), audit_events 0, evidence 0," in again
    assert len(export.read_text().split("\n")[:-1]) == 7


@pytest.mark.parametrize("days", ["3", "nan", "inf", "-inf"])
def test_a_retention_that_is_not_a_number_of_days_from_7_up_is_refused(conn: Conn, url: str, days: str) -> None:
    out = io.StringIO()
    assert main(["--database-url", url, "prune", f"--days={days}"], out=out) == 2
    assert "at least 7" in out.getvalue()


def test_prune_never_migrates_and_refuses_pending_migrations(blank_db: str) -> None:
    out = io.StringIO()
    assert main(["--database-url", blank_db, "prune"], out=out) == 1
    assert "migrations pending (0001, 0002, 0003, 0004)" in out.getvalue()
    assert "ddra-admin migrate" in out.getvalue()
    with psycopg.connect(blank_db) as c:
        assert c.execute("SELECT to_regclass('schema_migrations'), to_regclass('repair_runs')").fetchone() == (
            None,
            None,
        )


def test_prune_refuses_a_database_newer_than_the_code(conn: Conn, url: str) -> None:
    conn.execute("INSERT INTO schema_migrations (version, name, sha256) VALUES (99, 'later', 'x')")
    conn.commit()
    out = io.StringIO()
    assert main(["--database-url", url, "prune", "--apply"], out=out) == 1
    assert "newer than this code knows" in out.getvalue()


def test_a_connection_error_is_one_line_without_the_url(blank_db: str) -> None:
    bad = make_conninfo(blank_db, port="1", password="not-the-real-secret", connect_timeout="2")
    out = io.StringIO()
    assert main(["--database-url", bad, "prune"], out=out) == 1
    text = out.getvalue()
    assert text.startswith("ddra-admin: database error: OperationalError")
    assert text.splitlines()[1:] == ["ddra-admin: dry run: nothing was deleted."]
    assert "not-the-real-secret" not in text


def test_a_workflow_resumed_after_the_plan_is_kept(staged: Conn, url: str) -> None:
    client = DBOSClient(system_database_url=url)
    try:
        p = dbos_prune.plan(client, ["old-done"])
        assert p.workflows == ["old-done"]
        staged.execute("UPDATE dbos.workflow_status SET status = 'PENDING' WHERE workflow_uuid = 'old-done'")
        staged.commit()
        assert dbos_prune.recheck(client, p.workflows) == []
        staged.execute("UPDATE dbos.workflow_status SET status = 'SUCCESS' WHERE workflow_uuid = 'old-done'")
        staged.execute("UPDATE dbos.workflow_status SET status = 'ENQUEUED' WHERE workflow_uuid = 'child-done'")
        staged.commit()
        assert dbos_prune.recheck(client, p.workflows) == []  # a descendant counts too
    finally:
        client.destroy()


def test_batches_give_the_same_result(staged: Conn, url: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(prune, "RUN_BATCH", 1)
    monkeypatch.setattr(prune, "ROW_BATCH", 1)
    staged.execute(
        "INSERT INTO audit_events (run_id, kind, created_at) VALUES (NULL, 'x', now() - %s::interval)", (OLD,)
    )
    staged.commit()
    export = tmp_path / "audit.jsonl"
    text = _prune(url, "--apply", "--export-audit", str(export))
    assert "deleted: DBOS workflows 1 (and 1 child workflows), audit_events 2, evidence 2," in text
    assert "audit_events with no run 2 (all in the export file), processed webhook_inbox 1" in text
    assert len(export.read_text().split("\n")[:-1]) == 8


def test_without_dbos_tables_only_our_rows_are_counted(conn: Conn, url: str, tmp_path: Path) -> None:
    _run(conn, "old-done", 1, terminal=True)
    conn.commit()
    text = _prune(url, "--apply", "--export-audit", str(tmp_path / "audit.jsonl"))
    assert "audit_events 1, evidence 1," in text
    assert "no DBOS tables in this database" in text


def test_the_dbos_tables_docs_name_are_the_ones_its_delete_reaches(staged: Conn) -> None:
    """docs/OPERATIONS.md "Pruning" lists them: status, input, output and step outputs deleted by DBOS, and these
    by foreign-key cascade. A DBOS upgrade that changes the cascade fails here, so the list is updated."""
    rows = staged.execute(
        "SELECT conrelid::regclass::text FROM pg_constraint WHERE contype = 'f' AND confdeltype = 'c'"
        " AND confrelid = 'dbos.workflow_status'::regclass"
    ).fetchall()
    assert sorted(str(r[0]) for r in rows) == [
        "dbos.notifications",
        "dbos.streams",
        "dbos.workflow_events",
        "dbos.workflow_events_history",
    ]


def test_a_runs_notice_workflow_goes_with_it_and_holds_it_back_while_active(
    conn: Conn, url: str, tmp_path: Path
) -> None:
    """The drainer's notices (`<run id>:notice:<n>`) belong to their run: deleted with it; an active one keeps it."""
    runtime.configure(runtime.Runtime(MockProvider([]), PriceTable.load(PRICE_FILE), url, work_dir=tmp_path / "runs"))
    DBOS(config=dbos_config(url, name="ddra-prune-notice-test"))
    DBOS.launch()
    try:
        for wf in ("n-done", notice_id("n-done"), notice_id("n-done", 1), "n-held", notice_id("n-held")):
            with SetWorkflowID(wf):
                DBOS.start_workflow(pr_run, wf).get_result()  # no such run: ends at once
    finally:
        DBOS.destroy()
    conn.execute("UPDATE dbos.workflow_status SET status = 'PENDING' WHERE workflow_uuid = %s", (notice_id("n-held"),))
    conn.commit()
    client = DBOSClient(system_database_url=url)
    try:
        p = dbos_prune.plan(client, ["n-done", "n-held"])
        assert (p.runs, p.held) == (["n-done"], ["n-held"])
        assert p.workflows == ["n-done", notice_id("n-done"), notice_id("n-done", 1)]
        dbos_prune.delete(client, dbos_prune.recheck(client, p.workflows))
    finally:
        client.destroy()
    assert _workflows(conn) == {"n-held", notice_id("n-held")}


def test_dbos_workflows_are_in_the_file_before_dbos_deletes_them(
    staged: Conn, url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    export = tmp_path / "audit.jsonl"
    real_delete = dbos_prune.delete
    seen: list[set[str]] = []

    def delete_after_checking(client: DBOSClient, workflows: list[str]) -> None:
        if workflows:
            in_file = {x["row"]["workflow_id"] for x in _records(export) if x["table"] == "dbos_workflows"}
            assert in_file == {"old-done", "child-done"}
            assert {"old-done", "child-done"} <= _workflows(staged)  # still in DBOS at this point
            seen.append(in_file)
        real_delete(client, workflows)

    monkeypatch.setattr(dbos_prune, "delete", delete_after_checking)
    _prune(url, "--apply", "--export-audit", str(export))
    assert seen == [{"old-done", "child-done"}]
    assert not {"old-done", "child-done"} & _workflows(staged)


def test_a_failed_dbos_export_deletes_none_of_its_batch(
    staged: Conn, url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = (_per_run(staged, "audit_events"), _per_run(staged, "evidence"), _workflows(staged), _steps(staged))
    real_write = os.write

    def full_disk_on_dbos(fd: int, data: bytes | memoryview) -> int:
        if b'"table":"dbos_workflows"' in bytes(data):
            raise OSError(28, "No space left on device")
        return real_write(fd, data)

    monkeypatch.setattr(os, "write", full_disk_on_dbos)
    export = tmp_path / "audit.jsonl"
    out = io.StringIO()
    assert main(["--database-url", url, "prune", "--apply", "--export-audit", str(export)], out=out) == 1
    assert "audit export failed" in out.getvalue()
    assert "No space left" in out.getvalue()
    assert "nothing written by the failed write was deleted" in out.getvalue()
    after = (_per_run(staged, "audit_events"), _per_run(staged, "evidence"), _workflows(staged), _steps(staged))
    assert after == before
    assert export.read_text() == ""  # cut back: no half record


def test_a_notice_tree_is_exported_whole_and_only_what_is_exported_goes(staged: Conn, url: str, tmp_path: Path) -> None:
    _clone(staged, "child-done", "grandchild-done", "child-done")
    _clone(staged, "old-done", notice_id("old-done"), None)
    _clone(staged, "child-done", "notice-child", notice_id("old-done"))
    _clone(staged, "child-done", "notice-grandchild", "notice-child")
    before = _workflows(staged)
    export = tmp_path / "audit.jsonl"
    text = _prune(url, "--apply", "--export-audit", str(export))
    gone = before - _workflows(staged)
    expected = {"old-done", "child-done", "grandchild-done", notice_id("old-done"), "notice-child", "notice-grandchild"}
    assert gone == expected
    assert _exported_workflows(export) == expected
    assert "deleted: DBOS workflows 2 (and 4 child workflows)," in text  # counted from what was written


@pytest.mark.parametrize("change", ["child started", "resumed"])
def test_a_run_whose_workflows_change_during_the_export_is_kept_whole(
    staged: Conn, url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    real_export = dbos_export.export

    def change_after_writing(client: DBOSClient, workflows: list[str], write: dbos_export.Write) -> list[str]:
        written = real_export(client, workflows, write)
        if change == "child started":
            _clone(staged, "child-done", "late-child", "old-done")
        else:
            staged.execute("UPDATE dbos.workflow_status SET status = 'PENDING' WHERE workflow_uuid = 'child-done'")
            staged.commit()
        return written

    monkeypatch.setattr(dbos_export, "export", change_after_writing)
    audit_before = _per_run(staged, "audit_events")["old-done"]
    export = tmp_path / "audit.jsonl"
    text = _prune(url, "--apply", "--export-audit", str(export))
    assert "held back, a DBOS workflow still active: 3" in text
    assert "deleted: DBOS workflows 0 (and 0 child workflows)," in text
    assert {"old-done", "child-done"} <= _workflows(staged)
    assert ("late-child" in _workflows(staged)) == (change == "child started")
    assert _exported_workflows(export) == {"old-done", "child-done"}  # copies the next prune writes again
    assert _per_run(staged, "audit_events")["old-done"] == audit_before  # its rows stay with it
    assert "old-no-workflow" not in _per_run(staged, "audit_events")


def test_a_dbos_error_is_reported_plainly(
    staged: Conn, url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(client: DBOSClient, workflows: list[str]) -> None:
        raise sqlalchemy.exc.OperationalError("DELETE FROM x", {"p": "secret-parameter"}, Exception("server gone"))

    monkeypatch.setattr(dbos_prune, "delete", fail)
    before = (_per_run(staged, "audit_events"), _workflows(staged))
    out = io.StringIO()
    code = main(["--database-url", url, "prune", "--apply", "--export-audit", str(tmp_path / "a.jsonl")], out=out)
    text = out.getvalue()
    assert code == 1
    assert text.startswith("ddra-admin: DBOS error: OperationalError: ")
    assert "nothing of the run it was on was deleted" in text
    assert "secret-parameter" not in text
    assert "Traceback" not in text
    assert (_per_run(staged, "audit_events"), _workflows(staged)) == before


def test_a_failed_notice_write_leaves_the_runs_own_tree_in_dbos_and_says_so(
    staged: Conn, url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A run's trees are written one at a time: its own, then its notice. The notice's write fails."""
    _clone(staged, "old-done", notice_id("old-done"), None)
    real_write = os.write
    dbos_writes = {"n": 0}

    def full_disk_on_second_dbos_write(fd: int, data: bytes | memoryview) -> int:
        if b'"table":"dbos_workflows"' in bytes(data):
            dbos_writes["n"] += 1
            if dbos_writes["n"] == 2:
                raise OSError(28, "No space left on device")
        return real_write(fd, data)

    monkeypatch.setattr(os, "write", full_disk_on_second_dbos_write)
    export = tmp_path / "audit.jsonl"
    out = io.StringIO()
    assert main(["--database-url", url, "prune", "--apply", "--export-audit", str(export)], out=out) == 1
    assert _exported_workflows(export) == {"old-done", "child-done"}
    assert {"old-done", "child-done", notice_id("old-done")} <= _workflows(staged)
    assert "the DBOS workflows of the run it was on or of a run held back: those are still in the database" in (
        out.getvalue()
    )


def test_a_dbos_error_in_a_dry_run_says_nothing_was_deleted(
    staged: Conn, url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(client: DBOSClient, run_ids: list[str]) -> dbos_prune.Plan:
        raise sqlalchemy.exc.OperationalError("SELECT", {}, Exception("server gone"))

    monkeypatch.setattr(dbos_prune, "plan", fail)
    out = io.StringIO()
    assert main(["--database-url", url, "prune", "--export-audit", "/nonexistent/x.jsonl"], out=out) == 1
    assert out.getvalue().splitlines()[1:] == ["ddra-admin: dry run: nothing was deleted."]


def test_a_database_error_after_the_dbos_delete_says_what_went(
    staged: Conn, url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*args: object) -> prune.Counts:
        raise psycopg.errors.QueryCanceled("canceling statement due to statement timeout")

    monkeypatch.setattr(prune, "delete_runs", fail)
    export = tmp_path / "audit.jsonl"
    out = io.StringIO()
    assert main(["--database-url", url, "prune", "--apply", "--export-audit", str(export)], out=out) == 1
    text = out.getvalue()
    assert text.startswith("ddra-admin: database error: QueryCanceled")
    assert "The DBOS workflows of its batch may already be deleted; they are in the export file." in text
    assert not {"old-done", "child-done"} & _workflows(staged)  # what the message says can be true
    assert _exported_workflows(export) == {"old-done", "child-done"}
    assert "old-done" in _per_run(staged, "audit_events")  # our rows of the batch stay


def _traces(folder: Path, *run_ids: str) -> None:
    folder.mkdir(parents=True)
    for run_id in run_ids:
        Tracer(folder, run_id).append({"span_id": "s", "name": "x"})


@pytest.mark.parametrize("with_export", [False, True])
def test_the_trace_files_of_old_runs_go_with_apply_and_are_counted_without(
    staged: Conn, url: str, tmp_path: Path, trace_dir: Path, with_export: bool
) -> None:
    every_run = ("old-done", "old-wf-active", "old-child-active", "old-no-workflow", "live", "recent", "no-such-run")
    _traces(trace_dir, *every_run)
    files = {p.name for p in trace_dir.iterdir()}
    assert "would delete: trace files 2, in " in _prune(url)
    assert {p.name for p in trace_dir.iterdir()} == files
    export = ["--export-audit", str(tmp_path / "audit.jsonl")] if with_export else []
    text = _prune(url, "--apply", *export)
    assert f"deleted: trace files 2, in {trace_dir}" in text
    gone = files - {p.name for p in trace_dir.iterdir()}
    assert gone == {"old-done.spans.jsonl", "old-no-workflow.spans.jsonl"}
    assert "deleted: trace files 0, in " in _prune(url, "--apply", *export)


def test_a_missing_trace_folder_is_said(staged: Conn, url: str, trace_dir: Path) -> None:
    text = _prune(url)
    assert "would delete: trace files 0\n" in text
    assert f"no trace files read in: {trace_dir} (not there)" in text


def _superseded_pair(conn: Conn, *, later_age: str) -> None:
    """`old-done` started the PR's next run, `next`, from its own workflow: DBOS records it as a child."""
    conn.execute("UPDATE repair_runs SET pr_number = 7 WHERE run_id = 'old-done'")
    _run(conn, "next", 7, terminal=True, age=later_age)
    _clone(conn, "child-done", "next", "old-done")


def test_a_run_waits_for_the_later_run_its_workflow_started(staged: Conn, url: str, tmp_path: Path) -> None:
    _superseded_pair(staged, later_age="10 days")
    text = _prune(url, "--apply", "--export-audit", str(tmp_path / "a.jsonl"))
    assert "with a later run of the same PR that is newer: 1" in text
    assert {"old-done", "child-done", "next"} <= _workflows(staged)
    assert {"old-done", "next"} <= set(_per_run(staged, "audit_events"))


def test_a_run_and_its_later_run_go_in_one_prune(staged: Conn, url: str, tmp_path: Path) -> None:
    _superseded_pair(staged, later_age=OLD)
    _clone(staged, "old-done", notice_id("next"), None)
    planned = _prune(url, "--export-audit", "/nonexistent/x.jsonl")
    export = tmp_path / "a.jsonl"
    text = _prune(url, "--apply", "--export-audit", str(export))
    counts = "DBOS workflows 3 (and 1 child workflows), audit_events 3, evidence 3,"
    assert counts in planned
    assert counts in text
    assert "held back, a DBOS workflow still active: 2\n" in text
    assert not {"old-done", "child-done", "next", notice_id("next")} & _workflows(staged)
    assert not {"old-done", "next"} & set(_per_run(staged, "audit_events"))
    assert _exported_workflows(export) == {"old-done", "child-done", "next", notice_id("next")}
