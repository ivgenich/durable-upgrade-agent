from typing import Any

from ddra.shadow.fate import lookup
from tests.unit.shadow.fakes import FIX, HEAD, REPO, FakeGh, commit, merged_with_fix

PULL = f"repos/{REPO}/pulls/7"
COMMITS = f"repos/{REPO}/pulls/7/commits?per_page=100"
LISTING = f"repos/{REPO}/pulls?state=all&sort=created&direction=desc&per_page=100"


def _fate(answers: dict[str, Any]) -> Any:
    return lookup(FakeGh(answers), REPO, 7, HEAD, "left-pad")


def test_open_pr_is_open() -> None:
    assert _fate({PULL: {"state": "open", "merged_at": None}}).state == "open"


def test_merged_with_human_commits_is_fixed_on_the_last_commit() -> None:
    fate = _fate(merged_with_fix())
    assert (fate.state, fate.fix_sha) == ("fixed", FIX)
    assert fate.ref == f"https://github.com/{REPO}/commit/{FIX}"


def test_merged_as_the_bot_left_it() -> None:
    answers = merged_with_fix() | {COMMITS: [commit(HEAD, "dependabot[bot]")]}
    fate = _fate(answers)
    assert fate.state == "not_fixed"
    assert "merged as the bot left it" in fate.reason


def test_rebased_head_is_not_fixed() -> None:
    answers = merged_with_fix() | {COMMITS: [commit("d" * 40, "dependabot[bot]"), commit(FIX, "alice")]}
    assert "no longer in the merged PR" in _fate(answers).reason


def test_merge_commit_or_bot_commit_after_head() -> None:
    merge = merged_with_fix() | {COMMITS: [commit(HEAD, "dependabot[bot]"), commit(FIX, "alice", parents=2)]}
    assert "merge commit" in _fate(merge).reason
    bot = merged_with_fix() | {COMMITS: [commit(HEAD, "dependabot[bot]"), commit(FIX, "github-actions[bot]")]}
    assert "bot commit" in _fate(bot).reason


def test_closed_and_superseded_by_a_later_bot_pr() -> None:
    later = [{"number": 9, "title": "Bump left-pad from 1.0.0 to 2.1.0", "user": {"login": "dependabot[bot]"}}]
    fate = _fate({PULL: {"state": "closed", "merged_at": None}, LISTING: later})
    assert fate.state == "not_fixed"
    assert "superseded by bot PR #9" in fate.reason
    assert fate.ref.endswith("/pull/9")


def test_closed_and_fixed_in_a_human_pr() -> None:
    later = [
        {"number": 8, "title": "Bump left-padding", "user": {"login": "bob"}, "merged_at": "x"},  # another package
        {"number": 12, "title": "Upgrade left-pad to v2", "user": {"login": "bob"}, "merged_at": "2026-12-03"},
    ]
    fate = _fate({PULL: {"state": "closed", "merged_at": None}, LISTING: later})
    assert "fixed in human PR #12" in fate.reason


def test_closed_with_nothing_later_and_gone() -> None:
    assert "closed without merge" in _fate({PULL: {"state": "closed"}, LISTING: []}).reason
    assert "gone (404)" in _fate({}).reason
