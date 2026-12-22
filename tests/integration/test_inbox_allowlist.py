"""The allowlist applies to every delivery the inbox processes, so webhook mode and poll mode share it: a repo not
listed never gets a run (storage/inbox_processor.py, core/repo_settings.py)."""

from typing import Any

import pytest

from ddra.storage import inbox, runs
from ddra.storage.db import Conn
from ddra.storage.inbox_processor import NOT_ALLOWED, drain

pytestmark = pytest.mark.integration
ALLOWED = {"acme/widget"}


def _allowed(repo: str) -> bool:
    return repo.lower() in ALLOWED


def _opened(repo: str, number: int = 3, head: str = "h1") -> dict[str, Any]:
    return {
        "action": "opened",
        "repository": {"full_name": repo},
        "pull_request": {
            "number": number,
            "user": {"login": "dependabot[bot]", "type": "Bot"},
            "head": {"sha": head, "repo": {"full_name": repo}},
            "base": {"sha": "b1"},
        },
    }


def test_an_unlisted_repo_gets_no_run(conn: Conn) -> None:
    inbox.store(conn, delivery_id="d-1", event="pull_request", payload=_opened("evil/repo"))
    inbox.store(conn, delivery_id="d-2", event="pull_request", payload=_opened("Acme/Widget"))
    started: list[str] = []
    done = drain(conn, started.append, lambda _r: None, allowed=_allowed)
    assert [d.action for d in done] == [NOT_ALLOWED, "start_run"]
    assert started == ["ddra:v1:Acme/Widget:3:h1"]
    assert conn.execute("SELECT repo FROM repair_runs").fetchall() == [("Acme/Widget",)]
    unprocessed = conn.execute("SELECT count(*) FROM webhook_inbox WHERE processed_at IS NULL").fetchone()
    assert unprocessed == (0,)  # the refused delivery is done with, not retried


def test_a_run_that_exists_is_still_woken_after_its_repo_leaves_the_list(conn: Conn) -> None:
    run = runs.create(conn, repo="old/repo", pr_number=3, head_sha="h1", base_sha="b1")
    assert run is not None
    conn.commit()
    comment = {
        "action": "created",
        "repository": {"full_name": "old/repo"},
        "issue": {"number": 3, "pull_request": {"url": "u"}},
    }
    inbox.store(conn, delivery_id="c-1", event="issue_comment", payload=comment)
    woken: list[str] = []
    drain(conn, lambda _r: None, woken.append, allowed=_allowed)
    assert woken == [run.run_id]  # it can still read an approval or end; only new runs are refused


def test_a_new_head_on_an_unlisted_repo_wakes_its_active_run_and_starts_none(conn: Conn) -> None:
    """The repo left the list while a run waits on its PR; a push moves the head. The run is woken, so it reads the
    new head and ends; no new run starts."""
    run = runs.create(conn, repo="old/repo", pr_number=3, head_sha="h1", base_sha="b1")
    assert run is not None
    conn.commit()
    inbox.store(conn, delivery_id="p-2", event="pull_request", payload=_opened("old/repo", head="h2"))
    started: list[str] = []
    woken: list[str] = []
    done = drain(conn, started.append, woken.append, allowed=_allowed)
    assert [d.action for d in done] == ["wake_run"]
    assert (started, woken) == ([], [run.run_id])
    assert conn.execute("SELECT count(*) FROM repair_runs").fetchone() == (1,)
