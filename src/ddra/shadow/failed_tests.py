"""Discovery's check-run screen: keep a PR only when a failed check run on its head is a test job.

A check run counts as failed when its conclusion is failure, timed_out or startup_failure (the miner's set). Its name
must read as a test job (yield_screens.is_test_job is True: a word such as test, spec, jest, vitest, e2e). A PR with
no failed check run (none listed, or only a commit status failed) is dropped, and so is one whose failed checks have
names that do not say (deploy previews, audits, "build", "CI").

Check runs are read 100 to a page, at most MAX_PAGES pages (read_runs). When GitHub's `total_count` says there
are still more after that, and none read is a failed test job, the PR is dropped as "check runs incomplete".

Passes whose code_version includes the commit that added this module use this rule. Earlier passes, the three of
2026-12-17 among them, used the miner's rule (yield_screens.bump_failure_not_test): a PR was dropped only when every
failed check was a lint, format or typecheck job, so unclear names and an empty list were kept. The miner keeps that
rule; only shadow discovery uses this one.
"""

from typing import Any

from ddra.bench.real.mined import mine
from ddra.bench.real.mined.gh import Gh, NotFoundError
from ddra.bench.real.mined.yield_screens import FAILED_CONCLUSIONS, is_test_job

NO_FAILED_TEST_JOB = "no failed check is a test job"
MAX_PAGES = 3
PER_PAGE = 100


def read_runs(gh: Gh, repo: str, sha: str) -> Any:
    """The head's check runs, up to MAX_PAGES pages of PER_PAGE, merged into one answer; None when GitHub has none.
    Page 1 is the miner's request (mine._check_runs), so a recorded answer serves both."""
    page_one = mine._check_runs(gh, repo, sha)
    if not isinstance(page_one, dict) or not isinstance(page_one.get("check_runs"), list):
        return page_one
    runs = list(page_one["check_runs"])
    total = page_one.get("total_count")
    page = 1
    while isinstance(total, int) and total > len(runs) and page < MAX_PAGES:
        page += 1
        try:
            more = gh.rest(f"repos/{repo}/commits/{sha}/check-runs?per_page={PER_PAGE}&page={page}")
        except NotFoundError:
            break
        batch = more.get("check_runs") if isinstance(more, dict) else None
        if not isinstance(batch, list) or not batch:
            break
        runs += batch
    return page_one | {"check_runs": runs}


def failed_names(check_runs: Any) -> list[str]:
    """Names of the failed check runs (failure, timed_out, startup_failure), sorted, without repeats."""
    runs = check_runs.get("check_runs") if isinstance(check_runs, dict) else None
    if not isinstance(runs, list):
        return []
    return sorted({str(r.get("name", "")) for r in runs if isinstance(r, dict) and r.get("conclusion") in
                   FAILED_CONCLUSIONS})  # fmt: skip


def _incomplete(check_runs: Any) -> bool:
    """True when GitHub lists more check runs than were read."""
    if not isinstance(check_runs, dict) or not isinstance(runs := check_runs.get("check_runs"), list):
        return False
    total = check_runs.get("total_count")
    return isinstance(total, int) and total > len(runs)


def no_failed_test_job(check_runs: Any) -> str:
    """Why the head has no failed test job ("" when at least one failed check is a test job)."""
    failed = failed_names(check_runs)
    if any(is_test_job(name) is True for name in failed):
        return ""
    if _incomplete(check_runs):
        return f"{NO_FAILED_TEST_JOB}: check runs incomplete"  # over MAX_PAGES pages: dropped, not guessed
    if not failed:
        return f"{NO_FAILED_TEST_JOB}: no failed check runs"
    return f"{NO_FAILED_TEST_JOB}: failed {failed[:4]}"[:300]
