"""Why `ddra-admin runs retry` does not restart a run, or None: the service's own rules, checked in order.

First what the database says (the run, its PR's newest run, the allowlist), then what GitHub says about the PR now.
The rules are those the service applies to a new head (storage/inbox_processor.py, workflows/run_steps.py's
successor): a repo off the list, a closed PR, a PR that is not an update bot's, a head that is our own commit, and
more than MAX_RUNS_PER_HEAD runs for one head get no run.
"""

from typing import Any

from ddra.admin.retry_reasons import CRASHED, may_retry
from ddra.admin.retry_select import Candidate
from ddra.core.repo_settings import RepoPolicy
from ddra.core.states import TERMINAL, State
from ddra.github.event_router import refusal
from ddra.storage.reopen_guard import MAX_RUNS_PER_HEAD


def from_database(run: Candidate, policy: RepoPolicy, reasons: frozenset[str]) -> str | None:
    """`reasons`: the reasons a run may be retried for (retry_reasons.allowed)."""
    if run.state not in TERMINAL:
        return f"still active ({run.state.value}): only an ended run is retried"
    if run.state is State.FAILED and run.reason == CRASHED and CRASHED not in reasons:
        return f"a crash loop: retried only with --include-crashed ({CRASHED})"
    if not may_retry(run.state, run.reason, reasons):
        return "not an outage or a daily cap, so not retried"
    if run.retried_as is not None:
        return f"already retried as {run.retried_as}"
    if run.newest != run.run_id:
        return f"the PR has a newer run, {run.newest}"
    if not policy.allows(run.repo):
        return f"{run.repo} is not listed in {policy.source}"
    return None


def from_pull(
    run: Candidate, pull: dict[str, Any], *, our_commit: bool, head_runs: int, bots: frozenset[str]
) -> str | None:
    """`pull`: the REST pull object read now. `head_runs`: how many runs its current head has had. `bots`: the
    repo's update bots."""
    if pull.get("merged"):
        return "the PR is merged"
    if pull.get("state", "open") != "open":
        return "the PR is closed"
    if (why := refusal(run.repo, pull, bots)) is not None:
        return why
    if our_commit:
        return "the PR's head is a commit ddra pushed"
    if head_runs >= MAX_RUNS_PER_HEAD:
        return f"its head already had {head_runs} runs (limit {MAX_RUNS_PER_HEAD}; outage endings not counted)"
    return None
