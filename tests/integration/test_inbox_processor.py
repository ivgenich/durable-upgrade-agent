from typing import Any

import pytest

from ddra.publish import ledger
from ddra.storage import inbox
from ddra.storage.db import Conn
from ddra.storage.inbox_processor import drain

pytestmark = pytest.mark.integration


def _pr(action: str, head: str = "h1") -> dict[str, Any]:
    return {
        "action": action,
        "repository": {"full_name": "o/r"},
        "pull_request": {
            "number": 3,
            "user": {"login": "dependabot[bot]", "type": "Bot"},
            "head": {"sha": head, "repo": {"full_name": "o/r"}},
            "base": {"sha": "b1"},
        },
    }


def test_ten_duplicate_deliveries_make_one_run_and_one_start(conn: Conn) -> None:
    for _ in range(10):
        inbox.store(conn, delivery_id="d-1", event="pull_request", payload=_pr("opened"))
    started: list[str] = []
    drain(conn, started.append, lambda _r: None)
    assert started == ["ddra:v1:o/r:3:h1"]
    assert conn.execute("SELECT count(*) FROM repair_runs").fetchone() == (1,)


def test_a_new_head_while_a_run_is_active_wakes_it_instead_of_starting_another(conn: Conn) -> None:
    inbox.store(conn, delivery_id="d-1", event="pull_request", payload=_pr("opened"))
    inbox.store(conn, delivery_id="d-2", event="pull_request", payload=_pr("synchronize", head="h2"))
    started: list[str] = []
    woken: list[str] = []
    drain(conn, started.append, woken.append)
    assert (started, woken) == (["ddra:v1:o/r:3:h1"], ["ddra:v1:o/r:3:h1"])
    assert conn.execute("SELECT count(*) FROM repair_runs").fetchone() == (1,)


def test_our_own_commit_wakes_and_never_starts(conn: Conn) -> None:
    inbox.store(conn, delivery_id="d-1", event="pull_request", payload=_pr("opened"))
    drain(conn, lambda _r: None, lambda _r: None)
    ledger.record_intent(conn, op_key="k", run_id="ddra:v1:o/r:3:h1", repo="o/r", branch="b", parent_sha="h1")
    ledger.set_status(conn, "k", ledger.Status.CONFIRMED, result_sha="ours")
    inbox.store(conn, delivery_id="d-2", event="pull_request", payload=_pr("synchronize", head="ours"))
    started: list[str] = []
    woken: list[str] = []
    drain(conn, started.append, woken.append)
    assert (started, woken) == ([], ["ddra:v1:o/r:3:h1"])


def _open(conn: Conn, number: int, head: str) -> None:
    payload = _pr("opened", head=head)
    payload["pull_request"]["number"] = number
    inbox.store(conn, delivery_id=f"open-{number}", event="pull_request", payload=payload)


def _ci(event: str, head_sha: str, prs: list[int] | None = None) -> dict[str, Any]:
    body: dict[str, Any] = {"head_sha": head_sha, "pull_requests": [{"number": n} for n in prs or []]}
    return {"repository": {"full_name": "o/r"}, event: body}


@pytest.mark.parametrize("event", ["check_suite", "check_run", "workflow_run"])
def test_ci_event_wakes_only_the_pr_it_lists(conn: Conn, event: str) -> None:
    _open(conn, 3, "h1")
    _open(conn, 4, "h4")
    inbox.store(conn, delivery_id="d-ci", event=event, payload=_ci(event, "h4", prs=[4]))
    woken: list[str] = []
    drain(conn, lambda _r: None, woken.append)
    assert woken == ["ddra:v1:o/r:4:h4"]


def test_ci_event_without_prs_wakes_the_run_whose_head_matches(conn: Conn) -> None:
    _open(conn, 3, "h1")
    _open(conn, 4, "h4")
    drain(conn, lambda _r: None, lambda _r: None)
    ledger.record_intent(conn, op_key="k", run_id="ddra:v1:o/r:3:h1", repo="o/r", branch="b", parent_sha="h1")
    ledger.set_status(conn, "k", ledger.Status.CONFIRMED, result_sha="ours")
    for n in range(10):  # a burst: ten check runs on our pushed commit
        inbox.store(conn, delivery_id=f"d-{n}", event="check_run", payload=_ci("check_run", "ours"))
    inbox.store(conn, delivery_id="d-h4", event="check_suite", payload=_ci("check_suite", "h4"))
    inbox.store(conn, delivery_id="d-other", event="check_suite", payload=_ci("check_suite", "unrelated"))
    woken: list[str] = []
    drain(conn, lambda _r: None, woken.append)
    assert woken == ["ddra:v1:o/r:3:h1"] * 10 + ["ddra:v1:o/r:4:h4"]  # nothing for the unrelated sha


def test_ci_event_with_no_pr_or_sha_falls_back_to_the_repos_active_runs(conn: Conn) -> None:
    inbox.store(conn, delivery_id="d-1", event="pull_request", payload=_pr("opened"))
    inbox.store(conn, delivery_id="d-2", event="check_suite", payload={"repository": {"full_name": "o/r"}})
    woken: list[str] = []
    drain(conn, lambda _r: None, woken.append)
    assert woken == ["ddra:v1:o/r:3:h1"]


def test_a_comment_wakes_only_the_run_of_its_own_pr(conn: Conn) -> None:
    one, two = _pr("opened", "h1"), _pr("opened", "h2")
    two["pull_request"]["number"] = 4
    for delivery, payload in (("o1", one), ("o2", two)):
        inbox.store(conn, delivery_id=delivery, event="pull_request", payload=payload)
    drain(conn, lambda _: None, lambda _: None)
    comment = {"repository": {"full_name": "o/r"}, "issue": {"number": 3, "pull_request": {"url": "u"}}}
    inbox.store(conn, delivery_id="c1", event="issue_comment", payload=comment)
    woken: list[str] = []
    drain(conn, lambda _: None, woken.append)
    assert woken == ["ddra:v1:o/r:3:h1"]


def test_a_delivery_in_another_spelling_makes_no_second_run(conn: Conn) -> None:
    """One delivery names the repo as listed (O/R), one as GitHub spells it (o/r, in the PR's base repo): the run
    is made under GitHub's spelling and the second delivery finds it, so the PR never gets two runs."""
    github = {"full_name": "o/r", "id": 41}
    listed = _pr("opened")
    listed["repository"] = {"full_name": "O/R"}
    listed["pull_request"]["head"]["repo"] = github
    listed["pull_request"]["base"]["repo"] = github
    webhook = _pr("opened")
    webhook["pull_request"]["base"]["repo"] = github
    inbox.store(conn, delivery_id="poll-1", event="pull_request", payload=listed)
    inbox.store(conn, delivery_id="d-1", event="pull_request", payload=webhook)
    started: list[str] = []
    drain(conn, started.append, lambda _r: None)
    assert started == ["ddra:v1:o/r:3:h1"]
    assert conn.execute("SELECT count(*) FROM repair_runs").fetchone() == (1,)


def test_a_fork_pr_still_starts_nothing(conn: Conn) -> None:
    fork = _pr("opened")
    fork["pull_request"]["head"]["repo"] = {"full_name": "mallory/r", "id": 99}
    fork["pull_request"]["base"]["repo"] = {"full_name": "o/r", "id": 41}
    inbox.store(conn, delivery_id="d-1", event="pull_request", payload=fork)
    started: list[str] = []
    drain(conn, started.append, lambda _r: None)
    assert started == []
    assert conn.execute("SELECT count(*) FROM repair_runs").fetchone() == (0,)
