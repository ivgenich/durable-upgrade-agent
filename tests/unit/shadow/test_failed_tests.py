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


def test_more_check_runs_than_one_page_keeps_the_pr() -> None:
    runs = _runs(("deploy", "failure")) | {"total_count": 150}
    assert failed_tests.no_failed_test_job(runs) == ""
    assert failed_tests.no_failed_test_job(_runs(("deploy", "failure")) | {"total_count": 1}).startswith(
        NO_FAILED_TEST_JOB
    )
