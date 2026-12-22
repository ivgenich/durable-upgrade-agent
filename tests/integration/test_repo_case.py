"""A repo whose owner changes only the case of its name (Acme/Widget to acme/widget): webhooks then come in the new
spelling. The PR must still have one active run, and a head that already had a run must not get another."""

from typing import Any

import pytest

from ddra.core.states import State
from ddra.storage import inbox, runs
from ddra.storage.db import Conn
from ddra.storage.inbox_processor import drain

pytestmark = pytest.mark.integration
OLD, NEW = "Acme/Widget", "acme/widget"


def _pr(action: str, head: str, spelling: str, updated_at: str | None = None) -> dict[str, Any]:
    """A webhook as GitHub sends it once the repo has this spelling: the same in `repository` and `base.repo`."""
    repo = {"full_name": spelling, "id": 41}
    pull: dict[str, Any] = {
        "number": 3,
        "user": {"login": "dependabot[bot]", "type": "Bot"},
        "head": {"sha": head, "repo": repo},
        "base": {"sha": "b1", "repo": repo},
    }
    if updated_at:
        pull["updated_at"] = updated_at
    return {"action": action, "repository": {"full_name": spelling}, "pull_request": pull}


def _deliver(conn: Conn, delivery: str, payload: dict[str, Any], event: str = "pull_request") -> tuple[list[str], ...]:
    inbox.store(conn, delivery_id=delivery, event=event, payload=payload)
    started: list[str] = []
    woken: list[str] = []
    drain(conn, started.append, woken.append)
    return started, woken


def _count(conn: Conn) -> int:
    row = conn.execute("SELECT count(*) FROM repair_runs").fetchone()
    conn.commit()
    return int(str(row[0])) if row else 0


def test_a_new_head_in_the_new_spelling_wakes_the_active_run_instead_of_starting_another(conn: Conn) -> None:
    assert _deliver(conn, "d1", _pr("opened", "h1", OLD)) == (["ddra:v1:Acme/Widget:3:h1"], [])
    assert _deliver(conn, "d2", _pr("synchronize", "h2", NEW)) == ([], ["ddra:v1:Acme/Widget:3:h1"])
    assert _count(conn) == 1


def test_the_same_head_in_the_new_spelling_only_wakes_the_active_run(conn: Conn) -> None:
    _deliver(conn, "d1", _pr("opened", "h1", OLD))
    assert _deliver(conn, "d2", _pr("synchronize", "h1", NEW)) == ([], ["ddra:v1:Acme/Widget:3:h1"])
    assert _count(conn) == 1


def test_a_head_a_person_rejected_does_not_run_again_in_the_new_spelling(conn: Conn) -> None:
    _deliver(conn, "d1", _pr("opened", "h1", OLD))
    runs.transition(conn, "ddra:v1:Acme/Widget:3:h1", State.NEEDS_HUMAN, reason="rejected")
    conn.commit()
    assert _deliver(conn, "d2", _pr("synchronize", "h1", NEW)) == ([], [])
    assert _count(conn) == 1


def test_a_replayed_reopen_in_the_new_spelling_starts_nothing(conn: Conn) -> None:
    _deliver(conn, "d1", _pr("opened", "h1", OLD, "2026-01-01T00:00:00Z"))
    runs.transition(conn, "ddra:v1:Acme/Widget:3:h1", State.NEEDS_HUMAN, reason="rejected")
    conn.commit()
    assert _deliver(conn, "d2", _pr("reopened", "h1", NEW, "2026-01-01T00:00:00Z")) == ([], [])
    assert _count(conn) == 1


def test_a_ci_event_in_the_new_spelling_wakes_the_run(conn: Conn) -> None:
    _deliver(conn, "d1", _pr("opened", "h1", OLD))
    suite = {"check_suite": {"head_sha": "h1", "pull_requests": []}, "repository": {"full_name": NEW}}
    assert _deliver(conn, "d2", suite, event="check_suite") == ([], ["ddra:v1:Acme/Widget:3:h1"])
