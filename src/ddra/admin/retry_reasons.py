"""Which ended runs `ddra-admin runs retry` may restart: FAILED runs that an outage ended.

Only FAILED. A run that may have written to the PR's branch never ends FAILED: it ends NEEDS_HUMAN
(workflows/run_endings.py), and that stays a person's call. So a FAILED run left the branch as it was, and a new run
for the PR is safe in the same way a new head's run is.

Only outage reasons. Each is the end of a wait that ran out (workflows/durable_retry.py), a lost database connection
(workflows/pr_workflow.py), or a run whose workflow version was retired by an upgrade (app/drainer.py). None says
anything about the PR itself, so the same PR may well pass once the outage is over.

Never retried: a bug (`internal_error:*`), a workflow someone cancelled (`workflow_cancelled`), and every
NEEDS_HUMAN reason (a cap, a gate, a refusal, a person's reject, a timeout). A new head from the update bot still
starts a run for those, as before.

Only on request: a workflow that crashed again and again (CRASHED). A database that kept dropping can end runs this
way, but so can a bug that kills the process each time, and a retry of that would pay for the same calls again. So
it needs --include-crashed, and each such line says so.
"""

RETRYABLE: frozenset[str] = frozenset(
    {
        "service_unavailable",
        "model_unavailable",
        "github_unavailable",
        "docker_unavailable",
        "database_unavailable",
        "workflow_version_retired",
    }
)

CRASHED = "workflow_max_recovery_attempts_exceeded"


def allowed(include_crashed: bool) -> frozenset[str]:
    """The reasons a run may be retried for: RETRYABLE, plus CRASHED with --include-crashed."""
    return RETRYABLE | {CRASHED} if include_crashed else RETRYABLE
