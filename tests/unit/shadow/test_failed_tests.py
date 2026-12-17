"""Discovery's check-run screen: at least one failed check on head must be a test job."""

from typing import Any

import pytest

from ddra.shadow import failed_tests
from ddra.shadow.failed_tests import NO_FAILED_TEST_JOB


def _runs(*pairs: tuple[str, str]) -> dict[str, Any]:
    return {"check_runs": [{"name": name, "conclusion": conclusion} for name, conclusion in pairs]}


def test_a_failed_test_job_keeps_the_pr() -> None:
    assert failed_tests.no_failed_test_job(_runs(("test (20)", "failure"), ("lint", "success"))) == ""


def test_lint_and_test_both_failed_keeps_the_pr() -> None:
    assert failed_tests.no_failed_test_job(_runs(("eslint", "failure"), ("unit tests", "timed_out"))) == ""


@pytest.mark.parametrize("runs", [_runs(), {"check_runs": "not a list"}, None, _runs(("test", "success"))])
def test_no_failed_check_run_drops_the_pr(runs: Any) -> None:
    assert failed_tests.no_failed_test_job(runs) == f"{NO_FAILED_TEST_JOB}: no failed check runs"


def test_an_unclear_name_drops_the_pr() -> None:
    reason = failed_tests.no_failed_test_job(_runs(("Cloudflare Pages", "failure")))
    assert reason == f"{NO_FAILED_TEST_JOB}: failed ['Cloudflare Pages']"


@pytest.mark.parametrize("name", ["build", "CI", "build (macos-latest, dist)"])
def test_a_test_job_named_only_build_or_ci_is_missed(name: str) -> None:
    assert failed_tests.no_failed_test_job(_runs((name, "failure"))).startswith(NO_FAILED_TEST_JOB)


def test_lint_only_drops_the_pr() -> None:
    assert failed_tests.no_failed_test_job(_runs(("lint", "failure"), ("typecheck", "failure"))).startswith(
        NO_FAILED_TEST_JOB
    )


def test_a_cancelled_test_job_is_not_a_failure() -> None:
    assert failed_tests.no_failed_test_job(_runs(("test", "cancelled"))).startswith(NO_FAILED_TEST_JOB)


def test_the_reason_lists_at_most_four_names() -> None:
    reason = failed_tests.no_failed_test_job(_runs(*((f"deploy {n}", "failure") for n in range(9))))
    assert reason.count("deploy") == 4


def test_check_runs_still_incomplete_after_the_cap_drop_the_pr() -> None:
    runs = _runs(("deploy", "failure")) | {"total_count": 450}
    assert failed_tests.no_failed_test_job(runs) == f"{NO_FAILED_TEST_JOB}: check runs incomplete"
    with_test = _runs(("deploy", "failure"), ("test", "failure")) | {"total_count": 450}
    assert failed_tests.no_failed_test_job(with_test) == ""  # a failed test job read is enough
    assert failed_tests.no_failed_test_job(_runs(("deploy", "failure")) | {"total_count": 1}).startswith(
        f"{NO_FAILED_TEST_JOB}: failed"
    )


class PagedGh:
    """Check runs served 100 to a page; records every path asked."""

    def __init__(self, total: int, test_at: int | None = None) -> None:
        self.total, self.test_at, self.asked = total, test_at, list[str]()

    def rest(self, path: str) -> Any:
        self.asked.append(path)
        page = int(path.split("&page=")[1]) if "&page=" in path else 1
        start = (page - 1) * failed_tests.PER_PAGE
        names = range(start, min(start + failed_tests.PER_PAGE, self.total))
        runs = [{"name": "test" if n == self.test_at else f"deploy {n}", "conclusion": "failure"} for n in names]
        return {"total_count": self.total, "check_runs": runs}


def test_read_runs_reads_up_to_three_pages() -> None:
    gh = PagedGh(total=250, test_at=240)
    runs = failed_tests.read_runs(gh, "o/r", "a" * 40)  # type: ignore[arg-type]
    assert len(gh.asked) == 3
    assert gh.asked[0] == f"repos/o/r/commits/{'a' * 40}/check-runs?per_page=100"
    assert gh.asked[2].endswith("&page=3")
    assert len(runs["check_runs"]) == 250
    assert failed_tests.no_failed_test_job(runs) == ""


def test_read_runs_stops_at_the_cap_and_the_pr_is_dropped() -> None:
    gh = PagedGh(total=450, test_at=400)  # the test job sits on page 5, never read
    runs = failed_tests.read_runs(gh, "o/r", "a" * 40)  # type: ignore[arg-type]
    assert len(gh.asked) == failed_tests.MAX_PAGES
    assert len(runs["check_runs"]) == 300
    assert failed_tests.no_failed_test_job(runs) == f"{NO_FAILED_TEST_JOB}: check runs incomplete"


def test_read_runs_reads_one_page_when_it_holds_them_all() -> None:
    gh = PagedGh(total=5)
    failed_tests.read_runs(gh, "o/r", "a" * 40)  # type: ignore[arg-type]
    assert len(gh.asked) == 1
