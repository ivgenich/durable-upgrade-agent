"""`ddra-admin purge-repo` on real Postgres and real DBOS tables: what goes, what waits, what stays."""

import io
import json
from pathlib import Path

import psycopg
import pytest
from dbos import DBOS, SetWorkflowID

from ddra.admin import dbos_prune
from ddra.admin.cli import main
from ddra.agent.mock_provider import MockProvider
from ddra.agent.pricing import PriceTable
from ddra.core.states import State
from ddra.core.tracing import Tracer
from ddra.publish import ledger
from ddra.storage import prune, reopen_guard, runs
from ddra.storage.db import Conn
from ddra.workflows import runtime
from ddra.workflows.dbos_setup import dbos_config
from ddra.workflows.notice_ids import notice_id, op_key
from ddra.workflows.pr_workflow import pr_run
from tests.helpers import PRICE_FILE, db_url
from tests.integration.test_prune import _clone, _per_run, _records, _workflows

pytestmark = pytest.mark.integration
KEPT = ("repair_runs", "action_ledger", "usage_records", "call_intents", "spend_reservations")


def _run(conn: Conn, run_id: str, pr: int, *, repo: str = "Acme/Widget", hours: float = 30, ended: bool = True) -> None:
    conn.execute(
        "INSERT INTO repair_runs (run_id, repo, pr_number, initial_head_sha, base_sha, state, terminal, updated_at)"
        " VALUES (%s, %s, %s, 'h', 'b', %s, %s, now() - %s * interval '1 hour')",
        (run_id, repo, pr, State.NEEDS_HUMAN if ended else State.REPAIRING, ended, hours),
    )
    conn.execute("INSERT INTO audit_events (run_id, kind) VALUES (%s, 'transition')", (run_id,))
    conn.execute("INSERT INTO evidence (run_id, kind, sha256, content) VALUES (%s, 'patch', 's', '{}')", (run_id,))
    ledger.record_intent(conn, op_key=f"op-{run_id}", run_id=run_id, repo=repo, branch="b", parent_sha="h")
    conn.execute(
        "INSERT INTO usage_records (call_key, request_id, run_id, model, input_tokens, output_tokens, usd,"
        " pricing_version) VALUES (%s, 'r', %s, 'm', 1, 1, 0.01, 'p')",
        (f"{run_id}:1:1", run_id),
    )
    conn.execute("INSERT INTO call_intents (call_key, run_id, usd) VALUES (%s, %s, 0.1)", (f"{run_id}:1:1", run_id))
    conn.execute("INSERT INTO spend_reservations (call_key, run_id, usd) VALUES (%s, %s, 0.1)", (run_id, run_id))


def _delivery(conn: Conn, name: str, *, repo: str, processed_h: float | None, run_id: str | None = None) -> None:
    conn.execute(
        "INSERT INTO webhook_inbox (delivery_id, event, repo, payload, run_id, processed_at)"
        " VALUES (%s, 'pull_request', %s, '{}', %s, now() - %s * interval '1 hour')",
        (name, repo, run_id, processed_h),
    )


@pytest.fixture
def url(conn: Conn) -> str:
    return db_url(conn)


@pytest.fixture
def trace_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("DDRA_WORK_DIR", str(tmp_path / "work"))
    return tmp_path / "work" / "runs" / "traces"


@pytest.fixture
def staged(conn: Conn, url: str, tmp_path: Path, trace_dir: Path) -> Conn:
    """Runs of Acme/Widget in every condition, and one of another repo. Workflows as in test_prune.py."""
    names = ("done", "other-case", "child", "wf-active", "recent", "live", "elsewhere")
    runtime.configure(runtime.Runtime(MockProvider([]), PriceTable.load(PRICE_FILE), url, work_dir=tmp_path / "runs"))
    DBOS(config=dbos_config(url, name="ddra-purge-test"))
    DBOS.launch()
    try:
        for wf in names:
            with SetWorkflowID(wf):
                DBOS.start_workflow(pr_run, wf).get_result()  # no such run yet: ends at once
    finally:
        DBOS.destroy()
    _run(conn, "done", 1)
    _run(conn, "other-case", 2, repo="acme/widget")
    _run(conn, "wf-active", 3)
    _run(conn, "recent", 4, hours=23)
    _run(conn, "live", 5, ended=False)
    _run(conn, "elsewhere", 1, repo="acme/widget-2")
    conn.execute("UPDATE dbos.workflow_status SET parent_workflow_id = 'done' WHERE workflow_uuid = 'child'")
    conn.execute("UPDATE dbos.workflow_status SET status = 'PENDING' WHERE workflow_uuid IN ('wf-active', 'live')")
    conn.commit()
    _clone(conn, "done", notice_id("done"), None)
    _delivery(conn, "d-done", repo="ACME/widget", processed_h=30, run_id="done")
    _delivery(conn, "d-no-run", repo="Acme/Widget", processed_h=30)
    _delivery(conn, "d-held", repo="Acme/Widget", processed_h=30, run_id="wf-active")
    _delivery(conn, "d-recent", repo="Acme/Widget", processed_h=1)
    _delivery(conn, "d-open", repo="Acme/Widget", processed_h=None)
    _delivery(conn, "d-elsewhere", repo="acme/widget-2", processed_h=30)
    for repo in ("acme/widget", "acme/widget-2"):
        reopen_guard.record(conn, repo, 1, "h", "why")
    for delivery in ("d-no-run", "d-elsewhere"):
        conn.execute(
            "INSERT INTO audit_events (run_id, kind, data) VALUES (NULL, 'inbox_dead', %s)",
            (json.dumps({"delivery_id": delivery}),),
        )
    conn.execute("UPDATE audit_events SET created_at = now() - interval '30 hours' WHERE run_id IS NULL")
    conn.commit()
    trace_dir.mkdir(parents=True)
    for name in names:
        Tracer(trace_dir, name).append({"span_id": "s", "name": "x"})
    return conn


def _purge(url: str, *args: str, repo: str = "acme/WIDGET", code: int = 0) -> str:
    out = io.StringIO()
    assert main(["--database-url", url, "purge-repo", repo, *args], out=out) == code, out.getvalue()
    return out.getvalue()


def _everything(conn: Conn, trace_dir: Path) -> object:
    tables = ("audit_events", "evidence", "webhook_inbox", *KEPT)
    counts = [conn.execute(f"SELECT count(*) FROM {t}").fetchone() for t in tables]  # noqa: S608
    conn.commit()
    return counts, _workflows(conn), {p.name for p in trace_dir.iterdir()}


COUNTS = "DBOS workflows 3 (and 1 child workflows), audit_events 2, evidence 2, audit_events with no run 2"


def test_a_dry_run_counts_what_apply_deletes_and_deletes_nothing(staged: Conn, url: str, trace_dir: Path) -> None:
    before = _everything(staged, trace_dir)
    text = _purge(url)
    assert "Runs recorded: 5; may go: 2" in text
    assert "not ended 1, ended in the last 24 hours 1," in text
    assert "a DBOS workflow still active 1," in text
    assert f"would delete: {COUNTS} (no copy is made), processed webhook_inbox 2" in text
    assert "would delete: trace files 2, in " in text
    assert "dry run: nothing deleted" in text
    assert _everything(staged, trace_dir) == before


def test_apply_deletes_the_ended_runs_of_the_repo_in_any_case_and_nothing_else(
    staged: Conn, url: str, trace_dir: Path
) -> None:
    kept_before = [staged.execute(f"SELECT * FROM {t} ORDER BY 1").fetchall() for t in KEPT]  # noqa: S608
    text = _purge(url, "--apply")
    assert f"deleted: {COUNTS} (no copy is made), processed webhook_inbox 2" in text
    left = {"wf-active", "recent", "live", "elsewhere"}
    assert _workflows(staged) == left
    assert set(_per_run(staged, "audit_events")) == left
    assert set(_per_run(staged, "evidence")) == left
    assert {p.name for p in trace_dir.iterdir()} == {f"{r}.spans.jsonl" for r in left | {"child"}}
    assert [staged.execute(f"SELECT * FROM {t} ORDER BY 1").fetchall() for t in KEPT] == kept_before  # noqa: S608
    inbox = {str(r[0]) for r in staged.execute("SELECT delivery_id FROM webhook_inbox").fetchall()}
    assert inbox == {"d-held", "d-recent", "d-open", "d-elsewhere"}
    loose = staged.execute("SELECT kind, data FROM audit_events WHERE run_id IS NULL ORDER BY kind").fetchall()
    assert [k for k, _ in loose] == ["inbox_dead", "reopen_refused"]
    assert "acme/widget-2" in str(loose)
    staged.commit()
    for said in ("dumps, off-host copies", "stop a second run and a second push", "take it off the list"):
        assert said in text
    again = _purge(url, "--apply")
    assert "deleted: DBOS workflows 0 (and 0 child workflows), audit_events 0, evidence 0" in again


def test_a_head_that_had_a_run_still_gets_no_second_one(staged: Conn, url: str) -> None:
    _purge(url, "--apply")
    assert runs.has_run_for_head(staged, "acme/widget", 1, "h")


def test_an_export_gets_the_rows_before_they_go(staged: Conn, url: str, tmp_path: Path) -> None:
    export = tmp_path / "audit.jsonl"
    text = _purge(url, "--apply", "--export-audit", str(export))
    assert f"deleted: {COUNTS} (all in the export file)" in text
    rows = _records(export)
    assert sorted(r["table"] for r in rows) == ["audit_events"] * 4 + ["dbos_workflows"] * 4 + ["evidence"] * 2
    assert export.stat().st_mode & 0o777 == 0o600


def test_a_superseded_run_that_just_ended_keeps_its_successor_row(conn: Conn, url: str, trace_dir: Path) -> None:
    """Without that row the drainer's reaper would give the PR one more paid run."""
    _run(conn, "sup", 1, hours=2)
    conn.execute("UPDATE repair_runs SET state = 'SUPERSEDED' WHERE run_id = 'sup'")
    runs.record_successor(conn, "sup", None)
    conn.commit()
    assert "may go: 0" in _purge(url, "--apply")
    assert runs.unsettled_superseded(conn, min_age_s=0, max_age_s=24 * 3600) == []


@pytest.mark.parametrize(("status", "free"), [("INTENT", 0), ("UNKNOWN", 0), ("CONFIRMED", 1), ("NEEDS_HUMAN", 1)])
def test_a_run_waits_for_its_notice(conn: Conn, url: str, trace_dir: Path, status: str, free: int) -> None:
    _run(conn, "r", 1, hours=48)
    ledger.record_comment_intent(conn, op_key=op_key("r"), run_id="r", repo="Acme/Widget")
    conn.execute("UPDATE action_ledger SET status = %s WHERE op_key = %s", (status, op_key("r")))
    conn.commit()
    text = _purge(url, "--apply")
    assert f"may go: {free}" in text
    assert f"a notice or status check on GitHub not finished {1 - free}" in text


@pytest.mark.parametrize(
    ("final", "hours", "free"), [("false", 48, 0), ("true", 48, 1), ("false", 8 * 24, 1), (None, 48, 1)]
)
def test_a_run_waits_for_the_last_write_of_its_status_check(
    conn: Conn, url: str, trace_dir: Path, final: str | None, hours: float, free: int
) -> None:
    _run(conn, "r", 1, hours=hours)
    if final is not None:
        conn.execute(
            "INSERT INTO audit_events (run_id, kind, data) VALUES ('r', 'status_check', %s)", (f'{{"final": {final}}}',)
        )
    conn.commit()
    assert f"may go: {free}" in _purge(url, "--apply")
    assert (_per_run(conn, "evidence") == {}) == bool(free)


def test_a_run_waits_for_the_recent_run_its_workflow_started(staged: Conn, url: str) -> None:
    """DBOS deletes a workflow's children with it, and a superseded run's successor is one."""
    staged.execute("UPDATE dbos.workflow_status SET parent_workflow_id = 'done' WHERE workflow_uuid = 'recent'")
    staged.commit()
    text = _purge(url, "--apply")
    assert "a later run of the same PR held back 1" in text
    assert {"done", "child", "recent"} <= _workflows(staged)
    assert "done" in _per_run(staged, "audit_events")


def test_a_run_whose_workflow_is_resumed_meanwhile_is_kept_whole(
    staged: Conn, url: str, trace_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = dbos_prune.plan

    def then_resume(client: object, run_ids: list[str]) -> dbos_prune.Plan:
        found = real(client, run_ids)  # type: ignore[arg-type]
        staged.execute("UPDATE dbos.workflow_status SET status = 'PENDING' WHERE workflow_uuid = 'child'")
        staged.commit()
        return found

    monkeypatch.setattr(dbos_prune, "plan", then_resume)
    _purge(url, "--apply")
    assert {"done", "child", notice_id("done")} <= _workflows(staged)
    assert "done" in _per_run(staged, "audit_events")
    assert (trace_dir / "done.spans.jsonl").exists()
    assert staged.execute("SELECT 1 FROM webhook_inbox WHERE delivery_id = 'd-done'").fetchone()


def test_a_purge_that_stopped_is_finished_by_the_next_one(
    staged: Conn, url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*_args: object) -> int:
        raise psycopg.errors.QueryCanceled("canceling statement due to statement timeout")

    with monkeypatch.context() as m:
        m.setattr(prune, "delete_exported", fail)
        text = _purge(url, "--apply", code=1)
    assert "the purge is not finished" in text
    assert "done" not in _workflows(staged)
    assert "done" in _per_run(staged, "audit_events")
    assert "audit_events 2, evidence 2," in _purge(url, "--apply")
    assert "done" not in _per_run(staged, "audit_events")


def test_an_unknown_repo_and_a_bad_name_are_refused(staged: Conn, url: str) -> None:
    assert "no run and no delivery of acme/wigdet is recorded" in _purge(url, "--apply", repo="acme/wigdet", code=1)
    assert "expected OWNER/NAME" in _purge(url, "--apply", repo="acme", code=2)


def test_pending_migrations_are_refused(blank_db: str, trace_dir: Path) -> None:
    assert "migrations pending" in _purge(blank_db, "--apply", code=1)


def test_a_run_waits_for_the_next_run_whose_notice_is_still_active(staged: Conn, url: str) -> None:
    """The next run is a child of `done`, and its notice is not. Held back whole means its workflow stays too."""
    _run(staged, "child", 6)
    _clone(staged, "child", notice_id("child"), None)
    staged.execute("UPDATE dbos.workflow_status SET status = 'PENDING' WHERE workflow_uuid = %s", (notice_id("child"),))
    staged.commit()
    text = _purge(url, "--apply")
    assert {"done", "child", notice_id("child")} <= _workflows(staged)
    assert "may go: 1" in text  # other-case
    assert "child, done, wf-active. Still listed days after the run ended" in text


def test_the_export_names_the_run_of_each_workflow(staged: Conn, url: str, tmp_path: Path) -> None:
    _run(staged, "child", 6)
    staged.commit()
    file = tmp_path / "out.jsonl"
    _purge(url, "--apply", "--export-audit", str(file))
    rows = [json.loads(line)["row"] for line in file.read_text().splitlines() if '"dbos_workflows"' in line]
    assert {r["workflow_id"]: r["run_id"] for r in rows if r["workflow_id"] in ("done", "child")} == {
        "done": "done",
        "child": "child",
    }
