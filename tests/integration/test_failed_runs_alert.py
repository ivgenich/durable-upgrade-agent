"""The alerts for a model API that refuses us and for runs that keep failing (mac/failed_runs.py)."""

from pathlib import Path

import pytest

from ddra.mac import alerts, report
from ddra.storage.db import Conn
from tests.integration.test_mac_report import _beat, _spend

pytestmark = pytest.mark.integration


def _end(
    conn: Conn, pr: int, reason: str, *, min_ago: float, state: str = "FAILED", head: str = "h", repo: str = "me/repo"
) -> str:
    run_id = f"ddra:v1:{repo}:{pr}:{head}"
    conn.execute(
        "INSERT INTO repair_runs (run_id, repo, pr_number, initial_head_sha, base_sha, state, terminal, reason_code,"
        " updated_at) VALUES (%s, %s, %s, %s, 'b', %s, true, %s, now() - make_interval(secs => %s))",
        (run_id, repo, pr, head, state, reason, min_ago * 60),
    )
    conn.commit()
    return run_id


def _alerts(conn: Conn) -> list[alerts.Alert]:
    _beat(conn, 1)
    return alerts.check(report.gather(conn))


def test_three_failed_runs_alert_once_with_the_most_common_reason(conn: Conn, tmp_path: Path) -> None:
    good = _end(conn, 1, "", state="APPROVED_AWAITING_HUMAN_MERGE", min_ago=90)
    _end(conn, 2, "github_unavailable", min_ago=30)
    _end(conn, 3, "internal_error:KeyError", min_ago=20)
    assert _alerts(conn) == []  # two are not enough
    _end(conn, 4, "github_unavailable", min_ago=10)
    [alert] = _alerts(conn)
    assert alert.key == f"failing:{good}"
    assert "github_unavailable (2 of 3)" in alert.text
    assert "ddra-admin runs retry" in alert.text
    log = tmp_path / "sent.json"
    assert alerts.due([alert], log, now=1000.0) == [alert]
    _end(conn, 5, "github_unavailable", min_ago=5)  # the same episode
    assert alerts.due(_alerts(conn), log, now=1300.0) == []


def test_a_run_that_ends_otherwise_closes_the_episode(conn: Conn) -> None:
    for pr in (1, 2, 3):
        _end(conn, pr, "docker_unavailable", min_ago=60 - pr)
    [old] = _alerts(conn)
    good = _end(conn, 4, "no_ci", state="NEEDS_HUMAN", min_ago=40)
    assert _alerts(conn) == []
    for pr in (5, 6, 7):
        _end(conn, pr, "docker_unavailable", min_ago=20 - pr)
    [new] = _alerts(conn)
    assert (old.key, new.key) == ("failing:none", f"failing:{good}")


def test_one_pr_that_fails_again_and_again_does_not_alert(conn: Conn) -> None:
    for n in range(4):
        _end(conn, 1, "internal_error:KeyError", min_ago=20 - n, head=f"h{n}")
    assert _alerts(conn) == []


def test_old_failures_do_not_alert(conn: Conn) -> None:
    for pr in (1, 2, 3):
        _end(conn, pr, "github_unavailable", min_ago=25 * 60)
    assert _alerts(conn) == []


def test_an_upgrade_and_prs_that_moved_on_are_not_counted(conn: Conn) -> None:
    for pr in (1, 2, 3):
        _end(conn, pr, "workflow_version_retired", min_ago=50)
    assert _alerts(conn) == []
    for pr in (4, 5, 6):
        _end(conn, pr, "internal_error:KeyError", min_ago=30 - pr)
    _end(conn, 7, "head_moved", state="SUPERSEDED", min_ago=2)
    _end(conn, 8, "pr_closed", state="CANCELLED", min_ago=1)
    [alert] = _alerts(conn)
    assert "internal_error:KeyError (3 of 3)" in alert.text
    assert "does not retry this reason" in alert.text


def test_one_refused_run_alerts_at_once_until_a_call_is_answered(conn: Conn) -> None:
    run = _end(conn, 1, "model_refused", min_ago=1)
    [alert] = _alerts(conn)
    assert alert.key == "model_refused:never"
    for part in ("key", "credit", "DDRA_MODEL", "ddra-admin runs retry"):
        assert part in alert.text
    assert "me/repo" not in alert.text
    # A run that waited for a person ends well just after: no proof that the model answers.
    _end(conn, 2, "", state="APPROVED_AWAITING_HUMAN_MERGE", min_ago=0)
    assert [a.key for a in _alerts(conn)] == ["model_refused:never"]
    _spend(conn, run, 0.01)  # an answered call, after the refusal
    assert _alerts(conn) == []


def test_many_refused_runs_give_one_alert_and_a_later_refusal_a_new_one(conn: Conn) -> None:
    runs = [_end(conn, pr, "model_refused", min_ago=30 - pr) for pr in (1, 2, 3)]
    assert [a.key for a in _alerts(conn)] == ["model_refused:never"]
    _spend(conn, runs[0], 0.01)
    conn.execute("UPDATE usage_records SET created_at = now() - interval '10 minutes'")
    assert _alerts(conn) == []
    _end(conn, 4, "model_refused", min_ago=1)
    [new] = _alerts(conn)
    assert new.key.startswith("model_refused:")
    assert new.key != "model_refused:never"


def test_an_old_refusal_does_not_alert(conn: Conn) -> None:
    _end(conn, 1, "model_refused", min_ago=25 * 60)
    assert _alerts(conn) == []


def test_refusals_that_are_over_do_not_hide_a_new_outage(conn: Conn) -> None:
    runs = [_end(conn, pr, "model_refused", min_ago=30 - pr) for pr in (1, 2)]
    _spend(conn, runs[0], 0.01)
    conn.execute("UPDATE usage_records SET created_at = now() - interval '10 minutes'")
    _end(conn, 3, "github_unavailable", min_ago=1)
    [alert] = _alerts(conn)
    assert alert.key == "failing:none"
    assert "model_refused (2 of 3)" in alert.text


def test_a_call_that_timed_out_is_not_an_answer(conn: Conn) -> None:
    run = _end(conn, 1, "model_refused", min_ago=5)
    _spend(conn, run, 0.01)
    conn.execute("UPDATE usage_records SET request_id = 'local:1'")  # as the model step records a timeout
    assert [a.key for a in _alerts(conn)] == ["model_refused:never"]
