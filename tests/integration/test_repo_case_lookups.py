"""The run lookups by repo ignore letter case, as GitHub does: a run made under Acme/Widget is found under
acme/widget. Run ids keep the spelling they were made with."""

import pytest

from ddra.core.states import State
from ddra.storage import poll_targets, runs
from ddra.storage.db import Conn

pytestmark = pytest.mark.integration
OLD, NEW = "Acme/Widget", "acme/widget"


def _run(conn: Conn, repo: str, head: str) -> runs.Run:
    run = runs.create(conn, repo=repo, pr_number=3, head_sha=head, base_sha="b")
    assert run is not None
    conn.commit()
    return run


def test_one_active_run_per_pr_whatever_the_case(conn: Conn) -> None:
    _run(conn, OLD, "h1")
    assert runs.create(conn, repo=NEW, pr_number=3, head_sha="h2", base_sha="b") is None
    found = runs.active_for(conn, NEW, 3)
    assert found is not None
    assert found.run_id == "ddra:v1:Acme/Widget:3:h1"


def test_a_new_generation_counts_the_heads_runs_in_every_spelling(conn: Conn) -> None:
    old = _run(conn, OLD, "h1")
    runs.transition(conn, old.run_id, State.NEEDS_HUMAN, reason="rejected")
    conn.commit()
    assert runs.has_run_for_head(conn, NEW, 3, "h1")
    again = runs.create(conn, repo=NEW, pr_number=3, head_sha="h1", base_sha="b", generation=None)
    assert again is not None
    assert again.run_id == "ddra:v1:acme/widget:3:h1:g1"


def test_the_poller_finds_the_run_and_the_pr_in_the_other_spelling(conn: Conn) -> None:
    run = _run(conn, OLD, "h1")
    assert [w.run_id for w in poll_targets.active(conn, NEW)] == [run.run_id]
    assert poll_targets.known_prs(conn, NEW) == frozenset({3})


def _superseded_then_renamed(conn: Conn) -> runs.Run:
    """A run that ended SUPERSEDED ten minutes ago under the old spelling, then a newer run under the new one."""
    old = _run(conn, OLD, "h1")
    runs.transition(conn, old.run_id, State.SUPERSEDED, reason="head_moved")
    conn.execute(
        "UPDATE repair_runs SET created_at = now() - interval '20 minutes', updated_at = now() - interval '10 minutes'"
        " WHERE run_id = %s",
        (old.run_id,),
    )
    conn.commit()
    _run(conn, NEW, "h2")
    return old


def test_a_newer_run_in_the_other_spelling_counts_as_the_prs_newest(conn: Conn) -> None:
    _superseded_then_renamed(conn)
    assert runs.newer_run_for_other_head(conn, OLD, 3, "h1", "2000-01-01T00:00:00Z")


def test_a_superseded_run_is_settled_by_a_newer_run_in_the_other_spelling(conn: Conn) -> None:
    _superseded_then_renamed(conn)  # the PR's newest run is the new one: the old one needs no successor
    assert runs.unsettled_superseded(conn, min_age_s=60, max_age_s=86400) == []
