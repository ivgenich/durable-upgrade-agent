"""Discovery's pure rules: who counts as a new, unfixed, failing Dependabot PR."""

import dataclasses
from datetime import UTC, datetime

import pytest

from ddra.bench.real.mined.pr import Commit
from ddra.shadow import filters
from ddra.shadow.filters import OpenPr

BOT = "dependabot[bot]"


def pr(**changes: object) -> OpenPr:
    base = OpenPr(repo="o/r", number=1, title="Bump ky from 1.2.0 to 2.0.0", url="u", created_at="t", state="OPEN",
                  is_draft=False, author="dependabot", license="MIT", is_fork=False, is_archived=False,
                  language="TypeScript", base_ref="main", total_commits=1,
                  commits=(Commit("a" * 40, BOT, ("0" * 40,), ""),))  # fmt: skip
    return dataclasses.replace(base, **changes)  # type: ignore[arg-type]


def test_a_plain_open_bot_pr_passes() -> None:
    assert filters.first_screen(pr()) == ""


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"author": "renovate"}, "not Dependabot"),
        ({"state": "MERGED"}, "not open"),
        ({"is_draft": True}, "not open"),
        ({"license": "GPL-3.0"}, "licence GPL-3.0"),
        ({"license": ""}, "licence none"),
        ({"is_fork": True}, "fork"),
        ({"language": "Go"}, "primary language"),
        ({"total_commits": 2}, "2 commits"),
        ({"title": "Bump the npm group with 3 updates"}, "grouped"),
        (
            {
                "total_commits": 2,
                "commits": (Commit("a" * 40, BOT, ("0" * 40,), ""), Commit("b" * 40, "al", ("a" * 40,), "")),
            },
            "someone already pushed",
        ),
        ({"commits": (Commit("a" * 40, BOT, ("0" * 40, "1" * 40), ""),)}, "merge commit"),
    ],
)
def test_first_screen_reasons(changes: dict[str, object], reason: str) -> None:
    assert reason in filters.first_screen(pr(**changes))


def test_head_must_have_failed() -> None:
    assert filters.head_screen("FAILURE") == filters.head_screen("ERROR") == ""
    assert "not failed" in filters.head_screen("SUCCESS")
    assert "none" in filters.head_screen("")


def test_failing_check_names() -> None:
    conclusions = [("test", "failure"), ("lint", "success"), ("test", "timed_out"), ("e2e", "cancelled")]
    runs = {"check_runs": [{"name": n, "conclusion": c} for n, c in conclusions]}
    assert filters.failing_checks(runs) == ["e2e", "test"]
    assert filters.failing_checks(None) == []


def test_windows_cover_the_hours_in_slices() -> None:
    now = datetime(2026, 12, 16, 12, 30, 15, 999, tzinfo=UTC)
    got = filters.windows(now, 24, 6)
    assert got[0] == ("2026-12-15T12:30:15Z", "2026-12-15T18:30:15Z")
    assert got[-1][1] == "2026-12-16T12:30:15Z"
    assert len(got) == 4
    assert len(filters.windows(now, 5, 2)) == 3
    with pytest.raises(ValueError, match="positive"):
        filters.windows(now, 0, 6)


def test_search_query_is_read_only_and_narrow() -> None:
    q = filters.search_query("JavaScript", "A", "B")
    assert q.startswith("is:pr is:open archived:false author:app/dependabot status:failure")
    assert q.endswith("language:JavaScript created:A..B")


def test_screen_order_does_not_depend_on_input_order() -> None:
    keys = [f"o/r#{n}" for n in range(20)]
    assert filters.screen_order(keys) == filters.screen_order(list(reversed(keys)))
