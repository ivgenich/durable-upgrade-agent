"""ddra-mac report and alert on a real database: end states, spend, errors, stuck runs and the heartbeat."""

import io
import json
import time
import uuid
from pathlib import Path
from typing import Any

import psycopg
import pytest

from ddra.core.config import Settings
from ddra.mac import alerts, backup, cli, report
from ddra.mac.backup import BackupError
from ddra.storage import admission, heartbeat
from ddra.storage.db import Conn
from tests.helpers import db_url
from tests.stuck_seed import dbos_schema

pytestmark = pytest.mark.integration


def _run(conn: Conn, n: int, state: str, *, terminal: bool, reason: str | None = None, age_h: float = 0) -> str:
    run_id = f"ddra:v1:me/repo:{n}:h{n}"
    conn.execute(
        "INSERT INTO repair_runs (run_id, repo, pr_number, initial_head_sha, base_sha, state, terminal, reason_code,"
        " updated_at) VALUES (%s, 'me/repo', %s, %s, 'b', %s, %s, %s, now() - make_interval(hours => %s))",
        (run_id, n, f"h{n}", state, terminal, reason, age_h),
    )
    conn.commit()
    return run_id


def _spend(conn: Conn, run_id: str, usd: float) -> None:
    conn.execute(
        "INSERT INTO usage_records (call_key, request_id, run_id, model, input_tokens, output_tokens, usd,"
        " pricing_version) VALUES (%s, %s, %s, 'm', 1, 1, %s, 'v')",
        (f"{run_id}:1:1", uuid.uuid4().hex, run_id, usd),
    )
    conn.commit()


def _beat(conn: Conn, minutes_ago: float) -> None:
    heartbeat.beat(conn, version="ddra-5", ingest="poll", started=True)
    conn.execute("UPDATE service_heartbeat SET beat_at = now() - make_interval(mins => %s)", (minutes_ago,))
    conn.commit()


def _keys(conn: Conn, cap: float | None = None) -> list[str]:
    return sorted(a.key.split(":")[0] for a in alerts.check(report.gather(conn, daily_cap_usd=cap)))


def test_the_report_counts_end_states_spend_and_errors(conn: Conn) -> None:
    _beat(conn, 1)
    done = _run(conn, 1, "APPROVED_AWAITING_HUMAN_MERGE", terminal=True)
    _run(conn, 2, "FAILED", terminal=True, reason="internal_error:KeyError")
    _run(conn, 3, "NEEDS_HUMAN", terminal=True, reason="tests_pass_in_sandbox")
    _run(conn, 4, "FAILED", terminal=True, reason="old", age_h=30)  # outside the window
    _run(conn, 5, "AWAITING_APPROVAL", terminal=False)
    _spend(conn, done, 0.25)
    s = report.gather(conn, daily_cap_usd=2.0)
    assert s.ended == {"APPROVED_AWAITING_HUMAN_MERGE": 1, "FAILED": 1, "NEEDS_HUMAN": 1}
    assert s.active == {"AWAITING_APPROVAL": 1}
    assert s.spend_usd == pytest.approx(0.25)
    assert s.errors == {"FAILED internal_error:KeyError": 1}
    assert s.alive
    text = report.as_text(s)
    assert "spend: $0.25 of the $2.00 daily cap" in text
    assert "service: alive" in text


def test_a_run_with_no_step_for_two_hours_is_stuck_and_alerts(conn: Conn) -> None:
    _beat(conn, 1)
    stuck = _run(conn, 1, "REPAIRING", terminal=False, age_h=3)
    _run(conn, 2, "AWAITING_CI", terminal=False, age_h=1)
    s = report.gather(conn)
    assert [r.run_id for r in s.stuck] == [stuck]
    assert _keys(conn) == ["stuck"]


def test_a_recent_dbos_step_means_not_stuck(conn: Conn) -> None:
    """A run waiting for approval updates no run row for days, but its workflow records a poll step."""
    _beat(conn, 1)
    run_id = _run(conn, 1, "AWAITING_APPROVAL", terminal=False, age_h=48)
    dbos_schema(db_url(conn))
    conn.execute(  # the run's step 7 started its repair round, 3 days ago (DBOS records the child on it)
        "INSERT INTO dbos.operation_outputs (workflow_uuid, function_id, child_workflow_id, completed_at_epoch_ms)"
        " VALUES (%s, 7, %s || '-7', (EXTRACT(EPOCH FROM now() - interval '3 days') * 1000)::bigint)",
        (run_id, run_id),
    )
    conn.execute(
        "INSERT INTO dbos.operation_outputs (workflow_uuid, function_id, completed_at_epoch_ms) VALUES (%s || '-7', 1,"
        " (EXTRACT(EPOCH FROM now() - interval '10 minutes') * 1000)::bigint)",
        (run_id,),
    )
    conn.commit()
    assert report.gather(conn).stuck == []
    conn.execute(
        "UPDATE dbos.operation_outputs SET completed_at_epoch_ms = completed_at_epoch_ms - 3 * 3600 * 1000"
        " WHERE function_id = 1"
    )
    conn.commit()
    assert [r.run_id for r in report.gather(conn).stuck] == [run_id]


def test_a_run_waiting_to_start_too_long_alerts_and_is_reported(conn: Conn) -> None:
    """A waiting run is never stuck (it has no workflow yet), so its own check catches a service that never
    starts it."""
    _beat(conn, 1)
    old = _run(conn, 1, "RECEIVED", terminal=False)
    _run(conn, 2, "RECEIVED", terminal=False)
    conn.execute("UPDATE repair_runs SET waiting = true, created_at = now() - interval '7 hours' WHERE run_id = %s",
                 (old,))  # fmt: skip
    conn.execute("UPDATE repair_runs SET waiting = true WHERE run_id <> %s", (old,))
    conn.commit()
    s = report.gather(conn)
    assert s.stuck == []
    assert s.waiting == 2
    assert s.oldest_waiting is not None
    assert s.oldest_waiting.run_id == old
    assert f"waiting to start: 2, the oldest for 7.0 h: {old}" in report.as_text(s)
    assert _keys(conn) == ["waiting"]
    assert [a.key for a in alerts.check(s, waiting_after_s=8 * 3600)] == []
    conn.execute("UPDATE repair_runs SET created_at = now() WHERE run_id = %s", (old,))
    conn.commit()
    assert _keys(conn) == []


def test_a_run_parked_for_an_unlisted_repo_does_not_hide_a_real_stall(conn: Conn) -> None:
    """Parked (its repo left the allowlist) for 7 h, and a listed run stalled for 6.5 h: only the stall alerts. Once
    the repo is listed again, the parked run's wait counts from then."""
    _beat(conn, 1)
    parked = _run(conn, 1, "RECEIVED", terminal=False)
    stall = _run(conn, 2, "RECEIVED", terminal=False)
    conn.execute("UPDATE repair_runs SET waiting = true, repo = 'gone/repo', created_at = now() - interval '7 hours'"
                 " WHERE run_id = %s", (parked,))  # fmt: skip
    conn.execute("UPDATE repair_runs SET waiting = true, created_at = now() - interval '390 minutes'"
                 " WHERE run_id = %s", (stall,))  # fmt: skip
    conn.commit()
    assert admission.admit(conn, 0, lambda repo: repo != "gone/repo") == []  # the limit is full: both keep waiting
    s = report.gather(conn)
    assert (s.waiting, s.waiting_unlisted) == (1, 1)
    assert s.oldest_waiting is not None
    assert s.oldest_waiting.run_id == stall
    assert [a.key for a in alerts.check(s)] == [f"waiting:{stall}"]
    assert "waiting, repo not listed: 1" in report.as_text(s)
    admission.admit(conn, 0, lambda _repo: True)  # listed again
    s = report.gather(conn)
    assert (s.waiting, s.waiting_unlisted) == (2, 0)
    assert s.oldest_waiting is not None
    assert s.oldest_waiting.run_id == stall  # the parked run's wait starts again now, not 7 h ago
    admission.admit(conn, 0, lambda _repo: True)
    assert conn.execute("SELECT count(*) FROM audit_events WHERE run_id = %s", (parked,)).fetchone() == (2,)


# The per-run lookup 06afc65 shipped: the new query must give the same rows.
_LATERAL = (
    "SELECT r.run_id, EXTRACT(EPOCH FROM now() - greatest(r.created_at,"
    " CASE WHEN e.kind = 'waiting_listed' THEN e.created_at END)), coalesce(e.kind = ANY(%s), false)"
    " FROM repair_runs r LEFT JOIN LATERAL (SELECT a.kind, a.created_at FROM audit_events a"
    "  WHERE a.run_id = r.run_id AND a.kind = ANY(%s) ORDER BY a.id DESC LIMIT 1) e ON true"
    " WHERE r.waiting AND NOT r.terminal"
)


def test_waiting_runs_is_fast_on_a_large_audit_table_and_agrees_with_the_per_run_lookup(conn: Conn) -> None:
    ids = [_run(conn, n, "RECEIVED", terminal=False) for n in range(1, 101)]
    conn.execute("UPDATE repair_runs SET waiting = true, created_at = now() - pr_number * interval '1 hour'")
    kinds = ["admitted", "waiting_unlisted", "waiting_listed", "waiting_again", "proposal", "check"]
    conn.execute(
        "INSERT INTO audit_events (run_id, kind, created_at) SELECT (%s::text[])[1 + i %% 100],"
        " (%s::text[])[1 + (i * 7) %% 6], now() - i * interval '1 second' FROM generate_series(1, 200000) i",
        (ids, kinds),
    )
    conn.execute("ANALYZE audit_events")
    conn.commit()
    conn.execute("SET max_parallel_workers_per_gather = 0")  # one process, so `loops` counts scans, not workers
    plan = conn.execute(f"EXPLAIN (ANALYZE, COSTS OFF) {report.WAITING_SQL}", report.waiting_params()).fetchall()
    scans = [str(line[0]) for line in plan if "on audit_events" in str(line[0])]
    assert scans, plan
    assert all("loops=1)" in line for line in scans), scans  # read once, not once per waiting run
    began = time.monotonic()
    count, oldest, unlisted, held = report.waiting_runs(conn)
    took = time.monotonic() - began
    rows = conn.execute(_LATERAL, (list(admission.UNLISTED), list(admission.PARKING))).fetchall()
    ready = {str(r): float(str(w)) for r, w, u in rows if not u}
    assert (count, unlisted) == (len(ready), len(rows) - len(ready))
    assert held == []
    assert 0 < count < 100
    assert oldest is not None
    assert oldest.run_id == max(ready, key=lambda r: (ready[r], r))
    assert oldest.waited_s == pytest.approx(ready[oldest.run_id], abs=5)
    assert took < 1.0, f"waiting_runs took {took:.2f} s over 200k audit rows and 100 waiting runs"


def test_spend_over_80_percent_of_the_cap_alerts(conn: Conn) -> None:
    _beat(conn, 1)
    run_id = _run(conn, 1, "APPROVED_AWAITING_HUMAN_MERGE", terminal=True)
    _spend(conn, run_id, 0.79)
    assert _keys(conn, cap=1.0) == []
    _spend(conn, _run(conn, 2, "FAILED", terminal=True, reason="x"), 0.02)
    assert _keys(conn, cap=1.0) == ["spend"]
    assert _keys(conn, cap=None) == []  # no cap: no spend alert


def test_a_service_silent_for_over_30_minutes_is_down(conn: Conn) -> None:
    assert _keys(conn) == ["down"]  # never ran
    _beat(conn, 29)
    assert _keys(conn) == []
    _beat(conn, 31)
    assert _keys(conn) == ["down"]
    assert not report.gather(conn).alive


def test_an_alert_is_sent_once_then_again_after_the_repeat_time(tmp_path: Path) -> None:
    log = tmp_path / "sent.json"
    a = [alerts.Alert("down:x", "down")]
    assert alerts.due(a, log, now=1000.0) == a
    assert alerts.due(a, log, now=1000.0 + 60) == []
    assert alerts.due(a, log, now=1000.0 + alerts.REPEAT_S + 1) == a


def test_ddra_mac_alert_notifies_at_once(conn: Conn, tmp_path: Path) -> None:
    _beat(conn, 45)
    sent: list[list[str]] = []
    out = io.StringIO()
    settings = Settings(_env_file=("/does-not-exist.env",), database_url=db_url(conn))  # type: ignore[call-arg]
    log = tmp_path / "sent.json"

    def osascript(argv: list[str]) -> int:
        sent.append(argv)
        return 0

    args: dict[str, Any] = {"settings": lambda: settings, "osascript": osascript, "alert_log": lambda: log, "out": out}
    assert cli.main(["alert"], **args) == 0
    assert len(sent) == 1
    assert "no heartbeat for 45 min" in sent[0][-2]
    assert cli.main(["alert"], **args) == 0
    assert len(sent) == 1  # not repeated within REPEAT_S
    assert json.loads(log.read_text())
    cli.main(["notify"], **args)
    assert sent[-1][-1] == "ddra"
    assert "DOWN" in sent[-1][-2]


def test_restore_refuses_a_database_that_has_tables(conn: Conn, tmp_path: Path) -> None:
    dump = tmp_path / "x.dump"
    dump.write_bytes(b"PGDMP")
    called: list[list[str]] = []

    def run(argv: list[str], **_: Any) -> tuple[int, str]:
        called.append(argv)
        return 0, ""

    with pytest.raises(BackupError, match="already has"):
        backup.restore(dump, db_url(conn), run=run)
    assert called == []
    fresh = f"ddra_restore_t_{uuid.uuid4().hex[:8]}"
    target = db_url(conn).rsplit("/", 1)[0] + f"/{fresh}"
    try:
        backup.restore(dump, target, run=run)
        assert called[0][:3] == ["pg_restore", "--no-owner", "--exit-on-error"]
        assert called[0][-1].endswith(f"/{fresh}")
    finally:
        with psycopg.connect(db_url(conn).rsplit("/", 1)[0] + "/postgres", autocommit=True) as admin:
            admin.execute(f'DROP DATABASE IF EXISTS "{fresh}" WITH (FORCE)')


def test_another_runs_step_does_not_count_for_a_run_with_an_underscore(conn: Conn) -> None:
    """Run ids hold repo names, and `_` is a LIKE wildcard: me/my_app's stuck run must not borrow the recent step
    of me/myXapp's workflow."""
    _beat(conn, 1)
    stuck = "ddra:v1:me/my_app:1:h1"
    conn.execute(
        "INSERT INTO repair_runs (run_id, repo, pr_number, initial_head_sha, base_sha, state, terminal, updated_at)"
        " VALUES (%s, 'me/my_app', 1, 'h1', 'b', 'REPAIRING', false, now() - interval '3 hours')",
        (stuck,),
    )
    dbos_schema(db_url(conn))
    conn.execute(
        "INSERT INTO dbos.operation_outputs (workflow_uuid, function_id, child_workflow_id, completed_at_epoch_ms)"
        " VALUES ('ddra:v1:me/myXapp:1:h1', 4, 'ddra:v1:me/myXapp:1:h1-4', 0),"
        " ('ddra:v1:me/myXapp:1:h1-4', 1, NULL, (EXTRACT(EPOCH FROM now()) * 1000)::bigint)"
    )
    conn.commit()
    assert [r.run_id for r in report.gather(conn).stuck] == [stuck]
