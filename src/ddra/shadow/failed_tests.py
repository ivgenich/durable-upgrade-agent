"""Discovery's check-run screen (since 2026-12-17): keep a PR only when a failed check run on its head is a test job.

A check run counts as failed when its conclusion is failure, timed_out or startup_failure (the miner's set). Its name
must read as a test job (yield_screens.is_test_job is True: a word such as test, spec, jest, vitest, e2e). A PR with
no failed check run (none listed, or only a commit status failed) is dropped, and so is one whose failed checks have
names that do not say (deploy previews, audits, "build", "CI").

Before this date the miner's rule applied (yield_screens.bump_failure_not_test): a PR was dropped only when every
failed check was a lint, format or typecheck job, so unclear names and an empty list were kept. The miner keeps that
rule; only shadow discovery uses this one.
"""

from typing import Any

from ddra.bench.real.mined.yield_screens import FAILED_CONCLUSIONS, is_test_job

NO_FAILED_TEST_JOB = "no failed check is a test job"


def failed_names(check_runs: Any) -> list[str]:
    """Names of the failed check runs (failure, timed_out, startup_failure), sorted, without repeats."""
    runs = check_runs.get("check_runs") if isinstance(check_runs, dict) else None
    if not isinstance(runs, list):
        return []
    return sorted({str(r.get("name", "")) for r in runs if isinstance(r, dict) and r.get("conclusion") in
                   FAILED_CONCLUSIONS})  # fmt: skip


def no_failed_test_job(check_runs: Any) -> str:
    """Why the head has no failed test job ("" when at least one failed check is a test job)."""
    failed = failed_names(check_runs)
    if any(is_test_job(name) is True for name in failed):
        return ""
    if not failed:
        return f"{NO_FAILED_TEST_JOB}: no failed check runs"
    return f"{NO_FAILED_TEST_JOB}: failed {failed[:4]}"[:300]
