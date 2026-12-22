from typing import Any

import pytest

from ddra.core.update_bots import DEFAULT_UPDATE_BOTS
from ddra.github.event_router import FORK, canonical_repo, refusal, route
from ddra.github.signature import valid_signature


def _pr(action: str, author: str = "dependabot[bot]", fork: bool = False) -> dict[str, Any]:
    head_repo = "someone/fork" if fork else "o/r"
    return {
        "action": action,
        "repository": {"full_name": "o/r"},
        "pull_request": {
            "number": 7,
            "user": {"login": author, "type": "Bot" if author.endswith("[bot]") else "User"},
            "head": {"sha": "abc", "repo": {"full_name": head_repo}},
        },
    }


@pytest.mark.parametrize("action", ["opened", "synchronize"])
def test_bot_pr_starts_a_run(action: str) -> None:
    d = route("pull_request", _pr(action))
    assert (d.action, d.pr_number, d.head_sha) == ("start_run", 7, "abc")


def test_human_pr_is_ignored() -> None:
    assert route("pull_request", _pr("opened", author="alice")).action == "ignore"


def test_fork_pr_is_ignored() -> None:
    assert route("pull_request", _pr("opened", fork=True)).action == "ignore"


def test_our_own_push_does_not_start_a_new_run() -> None:
    assert route("pull_request", _pr("synchronize"), is_our_commit=True).action == "wake_run"


def test_reopened_bot_pr_starts_a_run() -> None:
    # The processor turns this into a wake when the PR still has an active run (runs.create returns None).
    d = route("pull_request", _pr("reopened"))
    assert (d.action, d.pr_number, d.head_sha) == ("start_run", 7, "abc")


def test_reopened_on_our_own_commit_only_wakes() -> None:
    assert route("pull_request", _pr("reopened"), is_our_commit=True).action == "wake_run"


def test_close_wakes_the_waiting_run() -> None:
    assert route("pull_request", _pr("closed")).action == "wake_run"


def test_auto_merge_armed_wakes_the_run_at_once() -> None:
    decision = route("pull_request", _pr("auto_merge_enabled"))
    assert (decision.action, decision.pr_number) == ("wake_run", 7)


@pytest.mark.parametrize("event", ["check_suite", "check_run", "workflow_run", "pull_request_review"])
def test_signals_wake(event: str) -> None:
    assert route(event, {"repository": {"full_name": "o/r"}}).action == "wake_run"


def test_a_comment_or_review_names_its_pr_and_a_plain_issue_comment_is_ignored() -> None:
    repo = {"full_name": "o/r"}
    on_pr = {"repository": repo, "issue": {"number": 1, "pull_request": {"url": "u"}}}
    assert (route("issue_comment", on_pr).action, route("issue_comment", on_pr).pr_number) == ("wake_run", 1)
    review = {"repository": repo, "pull_request": {"number": 2}}
    assert (route("pull_request_review", review).action, route("pull_request_review", review).pr_number) == (
        "wake_run",
        2,
    )
    assert route("issue_comment", {"repository": repo, "issue": {"number": 3}}).action == "ignore"


def test_unknown_event_is_ignored() -> None:
    assert route("star", {}).action == "ignore"


def test_signature() -> None:
    import hashlib
    import hmac

    body = b'{"a":1}'
    good = "sha256=" + hmac.new(b"s3cret", body, hashlib.sha256).hexdigest()
    assert valid_signature("s3cret", body, good)
    assert not valid_signature("s3cret", body + b" ", good)
    assert not valid_signature("s3cret", body, None)
    assert not valid_signature("s3cret", body, "sha1=" + good[7:])


@pytest.mark.parametrize("tail", [chr(0xE9) * 64, "a" * 63 + chr(0x2603), chr(0xDC80), ""])
def test_non_ascii_signature_is_simply_invalid(tail: str) -> None:
    assert valid_signature("s3cret", b"{}", "sha256=" + tail) is False


def _bump(head: dict[str, Any], base: dict[str, Any]) -> dict[str, Any]:
    return {
        "user": {"login": "dependabot[bot]", "type": "Bot"},
        "head": {"sha": "abc", "repo": head},
        "base": {"repo": base},
    }


def test_a_repo_listed_in_another_case_is_not_a_fork() -> None:
    """GitHub names ignore case: a PR of acme/widget is served when the repo is listed as Acme/Widget."""
    named = {"full_name": "acme/widget"}
    assert refusal("Acme/Widget", _bump(named, named), DEFAULT_UPDATE_BOTS) is None
    with_ids = {"full_name": "acme/widget", "id": 41}
    assert refusal("Acme/Widget", _bump(with_ids, with_ids), DEFAULT_UPDATE_BOTS) is None


def test_a_fork_is_told_by_its_repo_id() -> None:
    fork = _bump({"full_name": "mallory/widget", "id": 99}, {"full_name": "acme/widget", "id": 41})
    assert refusal("acme/widget", fork, DEFAULT_UPDATE_BOTS) == FORK
    assert (
        refusal("acme/widget", _bump({"full_name": "mallory/widget"}, {}), DEFAULT_UPDATE_BOTS) == FORK
    )  # no ids: by name
    assert (
        refusal("acme/widget", _bump({}, {"full_name": "acme/widget", "id": 41}), DEFAULT_UPDATE_BOTS) == FORK
    )  # a deleted fork


def test_the_canonical_name_is_github_s_spelling() -> None:
    pr = _bump({"full_name": "acme/widget"}, {"full_name": "acme/widget"})
    assert canonical_repo("Acme/Widget", pr) == "acme/widget"
    assert canonical_repo("Acme/Widget", {}) == "Acme/Widget"  # nothing from GitHub: as given
    renamed = _bump({}, {"full_name": "acme/gadget"})
    assert canonical_repo("acme/widget", renamed) == "acme/widget"  # only a change of case is adopted
