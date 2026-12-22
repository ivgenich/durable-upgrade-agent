"""Workflow decisions with the steps stubbed out (no DBOS, no database, no GitHub)."""

from pathlib import Path
from typing import Any

import pytest
from dbos import DBOS

from ddra.agent.mock_provider import MockProvider
from ddra.core.states import State
from ddra.github.errors import UnclearResponseError
from ddra.pricing import load_prices
from ddra.workflows import checkout_steps, durable_retry, runtime
from ddra.workflows import pr_steps as s
from ddra.workflows import pr_workflow as wf

PRE, OURS = "h1-pre-push", "c2-ours"


@pytest.fixture
def steps(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> list[tuple[Any, ...]]:
    """Record the bookkeeping steps instead of running them."""
    calls: list[tuple[Any, ...]] = []
    monkeypatch.setattr(wf, "_work_dir", lambda run_id: tmp_path / run_id)
    monkeypatch.setattr(s, "transition_step", lambda *a: calls.append(("transition", *a)))
    monkeypatch.setattr(s, "cleanup_step", lambda *a: calls.append(("cleanup", *a)))
    monkeypatch.setattr(s, "successor_step", lambda *a: calls.append(("successor", *a)))
    monkeypatch.setattr(s, "ci_step", lambda repo, sha: {"state": "success"})
    monkeypatch.setattr(s, "review_step", lambda repo, pr, sha, proposal_id=None: "approved")
    monkeypatch.setattr(DBOS, "sleep", lambda secs: calls.append(("sleep", secs)))
    runtime.configure(runtime.Runtime(MockProvider([]), load_prices(), "postgresql://unused", ci_settle_s=7.0))
    return calls


def _head(monkeypatch: pytest.MonkeyPatch, head: str, state: str = "open") -> None:
    monkeypatch.setattr(s, "pr_head_step", lambda repo, pr: {"head": head, "state": state})


def test_ci_wait_treats_the_pre_push_head_as_not_updated_yet(
    monkeypatch: pytest.MonkeyPatch, steps: list[tuple[Any, ...]]
) -> None:
    _head(monkeypatch, PRE)
    assert wf._ci_done("o/r", 1, OURS, PRE) is None
    _head(monkeypatch, OURS)
    assert wf._ci_done("o/r", 1, OURS, PRE) == {"state": "success"}
    _head(monkeypatch, "someone-else")
    assert wf._ci_done("o/r", 1, OURS, PRE) == {"state": "moved"}


def test_green_ci_counts_only_if_it_is_still_green_after_the_settle_pause(
    monkeypatch: pytest.MonkeyPatch, steps: list[tuple[Any, ...]]
) -> None:
    """F7: a check that registers after the first all-green read keeps the run waiting."""
    _head(monkeypatch, OURS)
    reads = [{"state": "success", "failing": []}, {"state": "pending", "failing": []}]
    monkeypatch.setattr(s, "ci_step", lambda repo, sha: reads.pop(0))
    assert wf._ci_done("o/r", 1, OURS, PRE) is None
    assert ("sleep", 7.0) in steps
    reads[:] = [{"state": "success", "failing": []}, {"state": "success", "failing": []}]
    assert wf._ci_done("o/r", 1, OURS, PRE) == {"state": "success", "failing": []}


def test_no_ci_after_the_settle_pause_ends_the_wait(
    monkeypatch: pytest.MonkeyPatch, steps: list[tuple[Any, ...]]
) -> None:
    """F7: a repo with no CI does not wait 6 hours; a check that registers during the pause is waited for."""
    _head(monkeypatch, OURS)
    reads = [{"state": "none", "failing": []}, {"state": "pending", "failing": []}]
    monkeypatch.setattr(s, "ci_step", lambda repo, sha: reads.pop(0))
    assert wf._ci_done("o/r", 1, OURS, PRE) is None
    reads[:] = [{"state": "none", "failing": []}, {"state": "none", "failing": []}]
    assert wf._ci_done("o/r", 1, OURS, PRE) == {"state": "none", "failing": []}
    assert steps.count(("sleep", 7.0)) == 2


def test_auto_merge_armed_after_our_push_ends_both_waits(
    monkeypatch: pytest.MonkeyPatch, steps: list[tuple[Any, ...]]
) -> None:
    """M8: the pre-push read cannot see auto-merge armed later; the CI and review waits read it on every poll."""
    monkeypatch.setattr(s, "pr_head_step", lambda repo, pr: {"head": OURS, "state": "open", "auto_merge": True})
    assert wf._ci_done("o/r", 1, OURS, PRE) == {"state": "auto_merge"}
    assert wf._reviewed("o/r", 1, OURS, PRE) == "auto_merge"


def test_review_wait_treats_the_pre_push_head_as_not_updated_yet(
    monkeypatch: pytest.MonkeyPatch, steps: list[tuple[Any, ...]]
) -> None:
    _head(monkeypatch, PRE)
    assert wf._reviewed("o/r", 1, OURS, PRE) is None
    _head(monkeypatch, OURS)
    assert wf._reviewed("o/r", 1, OURS, PRE) == "approved"
    _head(monkeypatch, "someone-else")
    assert wf._reviewed("o/r", 1, OURS, PRE) == "moved"


def test_stale_because_the_pr_closed_is_cancelled(steps: list[tuple[Any, ...]]) -> None:
    result = wf._stale("run", "o/r", 1, "PR is closed")
    assert (result["state"], result["reason"]) == ("CANCELLED", "pr_closed")
    assert not [c for c in steps if c[0] == "successor"]


def test_stale_because_the_proposal_is_gone_needs_a_human(steps: list[tuple[Any, ...]]) -> None:
    result = wf._stale("run", "o/r", 1, "proposal comment missing or no longer names this patch")
    assert (result["state"], result["reason"]) == ("NEEDS_HUMAN", "proposal_missing")
    assert not [c for c in steps if c[0] == "successor"]


def test_stale_because_the_head_moved_is_superseded(steps: list[tuple[Any, ...]]) -> None:
    result = wf._stale("run", "o/r", 1, "PR head moved to abc")
    assert (result["state"], result["reason"]) == ("SUPERSEDED", "stale_before_push")
    assert ("successor", "o/r", 1, "run") in steps


@pytest.mark.parametrize(
    ("detail", "ending"),
    [
        ("PR is closed: its branch was deleted", ("CANCELLED", "pr_closed")),
        ("PR author is not an update bot of this repo", ("NEEDS_HUMAN", "not_a_bump_pr")),
        ("too many comments: at least 5000", ("NEEDS_HUMAN", "too_many_comments")),
    ],
)
def test_each_stale_reason_has_its_ending(
    monkeypatch: pytest.MonkeyPatch, steps: list[tuple[Any, ...]], detail: str, ending: tuple[str, str]
) -> None:
    monkeypatch.setattr(s, "successor_step", lambda *a: pytest.fail("not superseded"))
    result = wf._stale("run", "o/r", 1, detail)
    assert (result["state"], result["reason"]) == ending


@pytest.mark.parametrize("recheck", [None, lambda: {"kind": "approved", "by": "mona", "reason": ""}])
def test_a_stale_answer_to_a_retried_push_ends_the_retries(monkeypatch: pytest.MonkeyPatch, recheck: Any) -> None:
    """publish_step read the PR before the write and found it closed: under a recorded `auto` (no recheck) too."""
    stale = {"status": "STALE", "sha": None, "reason": "PR is closed"}
    answers: list[dict[str, Any]] = [{"status": "UNKNOWN", "sha": None, "reason": "write_unclear"}, stale]
    monkeypatch.setattr(s, "publish_step", lambda *a: answers.pop(0))
    monkeypatch.setattr(s, "now_step", lambda: 0.0)
    monkeypatch.setattr(DBOS, "sleep", lambda _s: None)
    assert wf._publish("run", "o/r", "b", PRE, {}, "Fix", recheck) == stale


def test_unknown_publish_sleeps_and_reconciles_until_certain(monkeypatch: pytest.MonkeyPatch) -> None:
    outcomes = [{"status": "UNKNOWN", "reason": "timeout"}] * 3 + [{"status": "CONFIRMED", "sha": OURS}]
    slept: list[float] = []
    clock = iter(range(0, 10_000, 60))
    monkeypatch.setattr(s, "publish_step", lambda *a: outcomes.pop(0))
    monkeypatch.setattr(s, "now_step", lambda: float(next(clock)))
    monkeypatch.setattr(DBOS, "sleep", slept.append)
    pub = wf._publish("run", "o/r", "b", PRE, {}, "Fix")
    assert pub == {"status": "CONFIRMED", "sha": OURS}
    assert slept == list(wf.PUBLISH_BACKOFF_S[:3])


def test_unknown_publish_hands_over_after_the_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[int] = []
    clock = iter(float(t) for t in range(0, 10**7, 3600))

    def unknown(*_a: object) -> dict[str, str]:
        calls.append(1)
        return {"status": "UNKNOWN", "reason": "x"}

    monkeypatch.setattr(s, "publish_step", unknown)
    monkeypatch.setattr(s, "now_step", lambda: next(clock))
    monkeypatch.setattr(DBOS, "sleep", lambda _s: None)
    assert wf._publish("run", "o/r", "b", PRE, {}, "Fix")["status"] == "UNKNOWN"
    assert len(calls) == 25  # one call per hour for 24 hours, then the cap


def test_ensure_checkout_retries_a_transient_error(monkeypatch: pytest.MonkeyPatch) -> None:
    outcomes: list[Exception | str] = [UnclearResponseError("502"), "/work/head"]

    def flaky(repo: str, sha: str, dest: str) -> str:
        item = outcomes.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    monkeypatch.setattr(checkout_steps, "_checkout", flaky)
    monkeypatch.setattr("ddra.github.retry.time.sleep", lambda _s: None)
    assert checkout_steps.ensure_checkout("o/r", "sha", "/work/head") == "/work/head"


def test_ensure_checkout_waits_out_a_long_outage_with_plain_sleeps(monkeypatch: pytest.MonkeyPatch) -> None:
    """F3: past the short in-call retries (5 tries), the outage schedule takes over; its waits are not DBOS sleeps."""
    failures = [UnclearResponseError("502")] * 12
    waits: list[float] = []

    def flaky(repo: str, sha: str, dest: str) -> str:
        if failures:
            raise failures.pop(0)
        return dest

    monkeypatch.setattr(checkout_steps, "_checkout", flaky)
    monkeypatch.setattr("ddra.github.retry.time.sleep", lambda _s: None)
    monkeypatch.setattr(DBOS, "sleep", lambda _s: pytest.fail("a recorded sleep outside any step"))
    assert checkout_steps.ensure_checkout("o/r", "sha", "/work/head", sleep=waits.append) == "/work/head"
    assert waits == [30.0, 60.0]


def test_ensure_checkout_ends_as_github_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    def down(repo: str, sha: str, dest: str) -> str:
        raise UnclearResponseError("503")

    monkeypatch.setattr(checkout_steps, "_checkout", down)
    monkeypatch.setattr("ddra.github.retry.time.sleep", lambda _s: None)
    with pytest.raises(durable_retry.GitHubUnavailableError):
        checkout_steps.ensure_checkout("o/r", "sha", "/work/head", sleep=lambda _s: None)


def test_publish_backs_off_durably_and_honours_retry_after(monkeypatch: pytest.MonkeyPatch) -> None:
    answers = [
        {"status": "UNKNOWN", "sha": None, "reason": "write_unclear"},
        {"status": "UNKNOWN", "sha": None, "reason": "rate_limited", "retry_after_s": 600.0},
        {"status": "CONFIRMED", "sha": "c1", "reason": "created"},
    ]
    slept: list[float] = []
    monkeypatch.setattr(s, "publish_step", lambda *a: answers.pop(0))
    monkeypatch.setattr(s, "now_step", lambda: 0.0)
    monkeypatch.setattr(DBOS, "sleep", lambda secs: slept.append(secs))
    assert wf._publish("run", "o/r", "b", "h", {}, "Fix")["status"] == "CONFIRMED"
    assert slept == [wf.PUBLISH_BACKOFF_S[0], 600.0]  # a backoff between writes; Retry-After when it is longer


def test_auto_merge_on_the_pr_hands_over_instead_of_pushing(monkeypatch: pytest.MonkeyPatch) -> None:
    """M8: with auto-merge armed, our green commit would merge with no human review of the PR."""
    pull = {"head": "h", "state": "open", "auto_merge": True}
    monkeypatch.setattr(s, "pr_head_step", lambda repo, pr: pull)
    assert wf._publish_blocker("o/r", 1) == (State.NEEDS_HUMAN, "auto_merge_enabled")
    pull["auto_merge"] = False
    assert wf._publish_blocker("o/r", 1) is None
    pull["state"] = "closed"
    assert wf._publish_blocker("o/r", 1) == (State.CANCELLED, "pr_closed")


def test_the_pr_read_reports_auto_merge(tmp_path: Path) -> None:
    from ddra.agent.mock_provider import MockProvider
    from ddra.github.client import GitHubClient
    from ddra.pricing import load_prices
    from ddra.workflows import github_steps, runtime
    from tests.fakes import FakeGitHub

    fake = FakeGitHub()
    pr = fake.seed_pr("o/r", number=3)
    gh = GitHubClient(fake.client())
    runtime.configure(runtime.Runtime(MockProvider([]), load_prices(), "postgresql://unused", github=lambda _r: gh))
    read = github_steps.pr_head_step.__wrapped__.__wrapped__  # type: ignore[attr-defined]
    assert read("o/r", 3)["auto_merge"] is False
    pr.auto_merge = True
    assert read("o/r", 3)["auto_merge"] is True


def test_an_unclear_outcome_edit_is_tried_again_after_durable_sleeps(
    monkeypatch: pytest.MonkeyPatch, steps: list[tuple[Any, ...]]
) -> None:
    """F10: an outcome edit that stays UNKNOWN through the step's short retries is not left unwritten."""
    answers = ["UNKNOWN", "UNKNOWN", "CONFIRMED"]
    monkeypatch.setattr(s, "outcome_comment_step", lambda *a: answers.pop(0))
    wf._report_outcome("run", {"repo": "o/r", "comment_id": 5}, {"state": "NEEDS_HUMAN", "reason": "ci_failed"})
    assert answers == []
    assert [c for c in steps if c[0] == "sleep"] == [("sleep", 30.0), ("sleep", 60.0)]


def test_an_outcome_edit_that_never_lands_stops_after_the_schedule(
    monkeypatch: pytest.MonkeyPatch, steps: list[tuple[Any, ...]]
) -> None:
    calls: list[tuple[Any, ...]] = []

    def unclear(*args: Any) -> str:
        calls.append(args)
        return "UNKNOWN"

    monkeypatch.setattr(s, "outcome_comment_step", unclear)
    wf._report_outcome("run", {"repo": "o/r", "comment_id": 5}, {"state": "NEEDS_HUMAN", "reason": "ci_failed"})
    assert len(calls) == len(durable_retry.OUTAGE_DELAYS_S) + 1


def test_a_conflicting_pr_is_handed_over_instead_of_pushed(monkeypatch: pytest.MonkeyPatch) -> None:
    """Live 2026-12-14 (ddra-scratch#7): GitHub ran no CI on a conflicting PR and the run ended as no_ci."""
    pull = {"head": "h", "state": "open", "auto_merge": False, "conflict": True}
    monkeypatch.setattr(s, "pr_head_step", lambda repo, pr: pull)
    assert wf._publish_blocker("o/r", 1) == (State.NEEDS_HUMAN, "merge_conflict")
    pull["conflict"] = False
    assert wf._publish_blocker("o/r", 1) is None


def test_no_ci_on_a_conflicting_pr_ends_as_merge_conflict(
    monkeypatch: pytest.MonkeyPatch, steps: list[tuple[Any, ...]]
) -> None:
    pull = {"head": OURS, "state": "open", "auto_merge": False, "conflict": True}
    monkeypatch.setattr(s, "pr_head_step", lambda repo, pr: pull)
    monkeypatch.setattr(s, "ci_step", lambda repo, sha: {"state": "none", "failing": []})
    assert wf._ci_done("o/r", 1, OURS, PRE) == {"state": "merge_conflict"}
    pull["conflict"] = False
    assert wf._ci_done("o/r", 1, OURS, PRE) == {"state": "none", "failing": []}
    pull["conflict"] = True  # CI that did run (a push-triggered workflow) is still read as usual
    monkeypatch.setattr(s, "ci_step", lambda repo, sha: {"state": "success", "failing": []})
    assert wf._ci_done("o/r", 1, OURS, PRE) == {"state": "success", "failing": []}


def test_the_pr_read_reports_a_merge_conflict(tmp_path: Path) -> None:
    from ddra.github.client import GitHubClient
    from ddra.workflows import github_steps
    from tests.fakes import FakeGitHub

    fake = FakeGitHub()
    pr = fake.seed_pr("o/r", number=3)
    gh = GitHubClient(fake.client())
    runtime.configure(runtime.Runtime(MockProvider([]), load_prices(), "postgresql://unused", github=lambda _r: gh))
    read = github_steps.pr_head_step.__wrapped__.__wrapped__  # type: ignore[attr-defined]
    assert read("o/r", 3)["conflict"] is False
    pr.merge_conflict = True
    assert read("o/r", 3)["conflict"] is True


def test_a_mergeable_state_github_is_still_computing_is_not_a_conflict() -> None:
    from ddra.workflows import github_steps

    class Stub:
        def __init__(self) -> None:
            self.body: dict[str, Any] = {"head": {"sha": "h"}, "state": "open", "auto_merge": None}

        def get(self, path: str) -> dict[str, Any]:
            return self.body

    stub = Stub()
    runtime.configure(
        runtime.Runtime(MockProvider([]), load_prices(), "postgresql://unused", github=lambda _r: stub)  # type: ignore[arg-type,return-value]
    )
    read = github_steps.pr_head_step.__wrapped__.__wrapped__  # type: ignore[attr-defined]
    stub.body = {**stub.body, "mergeable": None, "mergeable_state": "unknown"}
    assert read("o/r", 3)["conflict"] is None  # unknown: the workflow reads again
    stub.body = {**stub.body, "mergeable": True, "mergeable_state": "clean"}
    assert read("o/r", 3)["conflict"] is False
    stub.body = {**stub.body, "mergeable": None, "mergeable_state": "dirty"}
    assert read("o/r", 3)["conflict"] is True
    stub.body = {**stub.body, "mergeable": False, "mergeable_state": "unknown"}
    assert read("o/r", 3)["conflict"] is True


def _reads(monkeypatch: pytest.MonkeyPatch, *conflicts: bool | None) -> list[int]:
    """pr_head_step answers these `conflict` values in turn (the last one repeats); returns the read counter."""
    count = [0]

    def read(repo: str, pr: int) -> dict[str, Any]:
        count[0] += 1
        value = conflicts[min(count[0], len(conflicts)) - 1]
        return {"head": OURS, "state": "open", "auto_merge": False, "conflict": value}

    monkeypatch.setattr(s, "pr_head_step", read)
    return count


def test_a_lazy_mergeable_is_read_again_before_the_push(
    monkeypatch: pytest.MonkeyPatch, steps: list[tuple[Any, ...]]
) -> None:
    """GitHub shows `mergeable: null` until it has computed it; the pre-push check waits for the answer."""
    reads = _reads(monkeypatch, None, True)
    assert wf._publish_blocker("o/r", 1) == (State.NEEDS_HUMAN, "merge_conflict")
    assert reads[0] == 2
    assert steps.count(("sleep", wf.MERGEABLE_RETRY_S)) == 1


def test_a_mergeable_still_unknown_after_the_reads_does_not_block_the_push(
    monkeypatch: pytest.MonkeyPatch, steps: list[tuple[Any, ...]]
) -> None:
    reads = _reads(monkeypatch, None)
    assert wf._publish_blocker("o/r", 1) is None
    assert reads[0] == wf.MERGEABLE_READS
    assert steps.count(("sleep", wf.MERGEABLE_RETRY_S)) == wf.MERGEABLE_READS - 1


def test_no_ci_reads_the_pr_again_before_it_ends(monkeypatch: pytest.MonkeyPatch, steps: list[tuple[Any, ...]]) -> None:
    """Our push makes GitHub compute `mergeable` anew: the poll's read is null, a fresh read finds the conflict."""
    monkeypatch.setattr(s, "ci_step", lambda repo, sha: {"state": "none", "failing": []})
    _reads(monkeypatch, None, None, True)
    assert wf._ci_done("o/r", 1, OURS, PRE) == {"state": "merge_conflict"}
    _reads(monkeypatch, False, True)  # known "no conflict" on the poll's read, but stale by now: read fresh anyway
    assert wf._ci_done("o/r", 1, OURS, PRE) == {"state": "merge_conflict"}
    _reads(monkeypatch, None)
    assert wf._ci_done("o/r", 1, OURS, PRE) == {"state": "none", "failing": [], "mergeable": "unknown"}


def test_the_fake_shows_mergeable_lazily_and_runs_no_ci_on_a_conflicting_pr() -> None:
    from ddra.github.client import GitHubClient
    from tests.fakes import FakeGitHub

    fake = FakeGitHub()
    pr = fake.seed_pr("o/r", number=3)
    gh = GitHubClient(fake.client())
    assert gh.get("/repos/o/r/pulls/3")["mergeable"] is True
    fake.push_external(pr.head_ref, {"a.txt": "1"}, repo="o/r")
    first, second = gh.get("/repos/o/r/pulls/3"), gh.get("/repos/o/r/pulls/3")
    assert (first["mergeable"], first["mergeable_state"]) == (None, "unknown")  # computing after the head moved
    assert (second["mergeable"], second["mergeable_state"]) == (True, "clean")
    assert fake.repo("o/r").check_runs.get(pr.head_sha)  # CI queued on a clean PR
    pr.conflict_on_next_push = True
    fake.push_external(pr.head_ref, {"a.txt": "2"}, repo="o/r")
    gh.get("/repos/o/r/pulls/3")
    assert gh.get("/repos/o/r/pulls/3")["mergeable_state"] == "dirty"
    assert not fake.repo("o/r").check_runs.get(pr.head_sha)  # GitHub runs no PR CI on a conflicting PR


@pytest.mark.parametrize(
    ("verdict", "retried"),
    [
        ({"kind": "approved", "by": "wanda", "reason": "comment 9"}, True),
        ({"kind": "stale", "by": None, "reason": "PR head moved to ours"}, True),  # maybe our own write: reconcile
        ({"kind": "pending", "by": None, "reason": "no valid approval yet"}, False),  # access lost, or delisted
        ({"kind": "rejected", "by": "wanda", "reason": "comment 10"}, False),
    ],
)
def test_every_publish_retry_reads_the_approval_again(
    monkeypatch: pytest.MonkeyPatch, verdict: dict[str, object], retried: bool
) -> None:
    """ddra-11: before each retry of an unclear write, the approval (and the approver's access) is read again."""
    answers: list[dict[str, object]] = [
        {"status": "UNKNOWN", "sha": None, "reason": "write_unclear"},
        {"status": "CONFIRMED", "sha": OURS},
    ]
    writes: list[int] = []
    checks: list[int] = []

    def publish(*_a: object) -> dict[str, object]:
        writes.append(1)
        return answers.pop(0)

    def recheck() -> dict[str, object]:
        checks.append(1)
        return verdict

    monkeypatch.setattr(s, "publish_step", publish)
    monkeypatch.setattr(s, "now_step", lambda: 0.0)
    monkeypatch.setattr(DBOS, "sleep", lambda _s: None)
    pub = wf._publish("run", "o/r", "b", PRE, {}, "Fix", recheck)
    assert checks == [1]  # none before the initial write (read just before it), one before the retry
    if retried:
        assert (pub["status"], len(writes)) == ("CONFIRMED", 2)
    else:
        assert (pub["status"], len(writes)) == ("WITHDRAWN", 1)
        assert str(pub["reason"]).startswith(str(verdict["kind"]))


def test_a_github_outage_during_the_publish_recheck_only_reconciles(monkeypatch: pytest.MonkeyPatch) -> None:
    """GitHub not answering the re-read is not a loss of approval: the retries go on, so a commit that did land is
    still recognised. But a retry it could not read is reconcile-only (write=False): no write goes out unread."""
    unclear: dict[str, object] = {"status": "UNKNOWN", "sha": None, "reason": "write_unclear"}
    answers: list[dict[str, object]] = [unclear, unclear, unclear, {"status": "CONFIRMED", "sha": OURS}]
    modes: list[bool] = []

    def publish(*a: object) -> dict[str, object]:
        modes.append(bool(a[6]) if len(a) > 6 else True)
        return answers.pop(0)

    def recheck() -> dict[str, object]:
        raise UnclearResponseError("502")

    monkeypatch.setattr(s, "publish_step", publish)
    monkeypatch.setattr(s, "now_step", lambda: 0.0)
    monkeypatch.setattr(DBOS, "sleep", lambda _s: None)
    assert wf._publish("run", "o/r", "b", PRE, {}, "Fix", recheck) == {"status": "CONFIRMED", "sha": OURS}
    assert modes == [True, False, False, False]  # the initial write, then reconcile only


def test_an_unread_reject_and_an_unlanded_write_never_write_again(monkeypatch: pytest.MonkeyPatch) -> None:
    """The write's answer is lost; a writer posts /ddra reject; then GitHub fails the comment and permission reads
    while git still answers. Every later call only reconciles, until the 24-hour cap ends it publish_unknown."""
    clock = iter(float(t) for t in range(0, 10**7, 3600))
    modes: list[bool] = []

    def publish(*a: object) -> dict[str, object]:
        modes.append(bool(a[6]) if len(a) > 6 else True)
        return {"status": "UNKNOWN", "sha": None, "reason": "not_read_again" if len(modes) > 1 else "write_unclear"}

    def recheck() -> dict[str, object]:
        raise UnclearResponseError("502")

    monkeypatch.setattr(s, "publish_step", publish)
    monkeypatch.setattr(s, "now_step", lambda: next(clock))
    monkeypatch.setattr(DBOS, "sleep", lambda _s: None)
    assert wf._publish("run", "o/r", "b", PRE, {}, "Fix", recheck)["status"] == "UNKNOWN"  # then publish_unknown
    assert modes[0] is True
    assert len(modes) == 25
    assert not any(modes[1:])


GONE = ["PR is closed", "proposal comment missing or no longer names this patch"]
UNCLEAR: dict[str, object] = {"status": "UNKNOWN", "sha": None, "reason": "write_unclear"}
NOT_THERE: dict[str, object] = {"status": "UNKNOWN", "sha": None, "reason": "not_read_again"}


def _gone_run(
    monkeypatch: pytest.MonkeyPatch, reason: str, answers: list[dict[str, object]], hours: bool = False
) -> tuple[dict[str, object], list[bool], list[int]]:
    """_publish with a re-read that says the PR or the proposal is gone. Returns its result, the write flag of each
    publish call, and how often the approval was read."""
    modes: list[bool] = []
    reads: list[int] = []

    def publish(*a: object) -> dict[str, object]:
        modes.append(bool(a[6]) if len(a) > 6 else True)
        return answers.pop(0) if answers else UNCLEAR

    def recheck() -> dict[str, object]:
        reads.append(1)
        return {"kind": "stale", "by": None, "reason": reason}

    clock = iter(float(t) for t in range(0, 10**7, 3600))
    monkeypatch.setattr(s, "publish_step", publish)
    monkeypatch.setattr(s, "now_step", (lambda: next(clock)) if hours else (lambda: 0.0))
    monkeypatch.setattr(DBOS, "sleep", lambda _s: None)
    return wf._publish("run", "o/r", "b", PRE, {}, "Fix", recheck), modes, reads


@pytest.mark.parametrize("reason", GONE)
def test_a_pr_closed_or_a_proposal_deleted_during_the_retries_stops_them(
    monkeypatch: pytest.MonkeyPatch, reason: str
) -> None:
    """The branch is read in full without our commit (not_read_again): ended as before the push."""
    pub, modes, _ = _gone_run(monkeypatch, reason, [UNCLEAR, NOT_THERE])
    assert pub == {"status": "STALE", "sha": None, "reason": reason}
    assert modes == [True, False]  # the initial write, then a reconcile that cannot write
    ended: list[tuple[object, ...]] = []

    def end(*a: object, **_k: object) -> dict[str, object]:
        ended.append(a)
        return {}

    monkeypatch.setattr(wf, "_end", end)
    wf._stale("run", "o/r", 1, reason)
    assert ended[0][2] == ("pr_closed" if reason.startswith("PR is") else "proposal_missing")


@pytest.mark.parametrize("reason", GONE)
def test_a_gone_pr_with_an_unclear_reconcile_keeps_reconciling_and_says_a_commit_may_have_landed(
    monkeypatch: pytest.MonkeyPatch, reason: str
) -> None:
    """The write's answer was lost, the PR closes, and GitHub does not answer the reconcile either: not STALE (that
    would say nothing was pushed). It reconciles, never writes and never reads the approval again, until the
    24-hour cap ends it publish_unknown, naming why it stopped writing."""
    pub, modes, reads = _gone_run(monkeypatch, reason, [UNCLEAR], hours=True)
    assert pub["status"] == "UNKNOWN"
    assert str(pub["reason"]).endswith(f"then {reason}")
    assert modes[0]
    assert not any(modes[1:])
    assert len(modes) > 3
    assert reads == [1]


@pytest.mark.parametrize("reason", GONE)
def test_a_gone_pr_whose_commit_shows_up_later_is_confirmed(monkeypatch: pytest.MonkeyPatch, reason: str) -> None:
    landed: dict[str, object] = {"status": "CONFIRMED", "sha": OURS, "reason": "reconciled"}
    pub, modes, _ = _gone_run(monkeypatch, reason, [UNCLEAR, UNCLEAR, UNCLEAR, landed])
    assert pub == landed
    assert modes == [True, False, False, False]


@pytest.mark.parametrize("reason", GONE)
def test_a_gone_pr_on_a_branch_someone_else_moved_is_stale(monkeypatch: pytest.MonkeyPatch, reason: str) -> None:
    """The branch was read and moved on without our commit: nothing of ours landed, so it ends as before the push."""
    moved: dict[str, object] = {"status": "REJECTED", "sha": None, "reason": "branch_moved"}
    pub, modes, _ = _gone_run(monkeypatch, reason, [UNCLEAR, UNCLEAR, moved])
    assert pub == {"status": "STALE", "sha": None, "reason": reason}
    assert modes == [True, False, False]


def test_a_gone_pr_does_not_hide_a_removed_commit(monkeypatch: pytest.MonkeyPatch) -> None:
    removed: dict[str, object] = {"status": "NEEDS_HUMAN", "sha": None, "reason": "commit_removed"}
    pub, _, _ = _gone_run(monkeypatch, "PR is closed", [UNCLEAR, removed])
    assert pub == removed


def test_a_moved_head_during_the_retries_keeps_the_publishers_own_check(monkeypatch: pytest.MonkeyPatch) -> None:
    """Our own earlier write may have moved the head: keep going; the publisher confirms ours or refuses a moved
    branch (expected_head), and never writes on it."""
    answers: list[dict[str, object]] = [
        {"status": "UNKNOWN", "sha": None, "reason": "write_unclear"},
        {"status": "REJECTED", "sha": None, "reason": "branch_moved"},
    ]
    monkeypatch.setattr(s, "publish_step", lambda *a: answers.pop(0))
    monkeypatch.setattr(s, "now_step", lambda: 0.0)
    monkeypatch.setattr(DBOS, "sleep", lambda _s: None)
    stale = {"kind": "stale", "by": None, "reason": "PR head moved to x"}
    assert wf._publish("run", "o/r", "b", PRE, {}, "Fix", lambda: stale)["status"] == "REJECTED"


def test_a_moved_head_read_never_covers_a_write(monkeypatch: pytest.MonkeyPatch) -> None:
    """The read sees a moved head (it stops before the comments), then the branch is force-pushed back before the
    retry: that retry only reconciles. The next retry reads the approval again, and only then may write."""
    unclear: dict[str, object] = {"status": "UNKNOWN", "sha": None, "reason": "write_unclear"}
    answers: list[dict[str, object]] = [unclear, unclear, {"status": "CONFIRMED", "sha": OURS}]
    modes: list[bool] = []

    def publish(*a: object) -> dict[str, object]:
        modes.append(bool(a[6]) if len(a) > 6 else True)
        return answers.pop(0)

    read_list: list[dict[str, Any]] = [
        {"kind": "stale", "by": None, "reason": "PR head moved to x"},
        {"kind": "approved", "by": "wanda", "reason": "comment 9"},
    ]
    reads = iter(read_list)
    monkeypatch.setattr(s, "publish_step", publish)
    monkeypatch.setattr(s, "now_step", lambda: 0.0)
    monkeypatch.setattr(DBOS, "sleep", lambda _s: None)
    assert wf._publish("run", "o/r", "b", PRE, {}, "Fix", lambda: next(reads))["status"] == "CONFIRMED"
    assert modes == [True, False, True]


def test_a_write_that_landed_before_the_pr_closed_is_still_recognised(monkeypatch: pytest.MonkeyPatch) -> None:
    """Our unclear write landed; the PR was closed before GitHub moved its head. The last reconcile finds our
    commit: it goes the CONFIRMED way (the CI wait then ends the run pr_closed with the commit recorded)."""
    answers: list[dict[str, object]] = [
        {"status": "UNKNOWN", "sha": None, "reason": "write_unclear"},
        {"status": "CONFIRMED", "sha": OURS, "reason": "reconciled"},
    ]
    modes: list[bool] = []

    def publish(*a: object) -> dict[str, object]:
        modes.append(bool(a[6]) if len(a) > 6 else True)
        return answers.pop(0)

    monkeypatch.setattr(s, "publish_step", publish)
    monkeypatch.setattr(s, "now_step", lambda: 0.0)
    monkeypatch.setattr(DBOS, "sleep", lambda _s: None)
    closed = {"kind": "stale", "by": None, "reason": "PR is closed"}
    pub = wf._publish("run", "o/r", "b", PRE, {}, "Fix", lambda: closed)
    assert (pub["status"], pub["sha"]) == ("CONFIRMED", OURS)
    assert modes == [True, False]
