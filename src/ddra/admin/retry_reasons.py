"""Which ended runs `ddra-admin runs retry` may restart: FAILED runs that an outage ended.

Only FAILED. A run that may have written to the PR's branch never ends FAILED: it ends NEEDS_HUMAN
(workflows/run_endings.py), and that stays a person's call. So a FAILED run left the branch as it was, and a new run
for the PR is safe in the same way a new head's run is.

Only outage reasons. Each is the end of a wait that ran out (workflows/durable_retry.py), a model API that refused the
operator's key, account or model id (workflows/model_refusal.py), a lost database connection
(workflows/pr_workflow.py), or a run whose workflow version was retired by an upgrade (app/drainer.py). None says
anything about the PR itself, so the same PR may well pass once the outage is over.

Never retried: a bug (`internal_error:*`), a workflow someone cancelled (`workflow_cancelled`), and every
NEEDS_HUMAN reason (a cap, a gate, a refusal, a person's reject, a timeout). A new head from the update bot still
starts a run for those, as before.

Only on request: a workflow that crashed again and again (CRASHED). A database that kept dropping can end runs this
way, but so can a bug that kills the process each time, and a retry of that would pay for the same calls again. So
it needs --include-crashed, and each such line says so.
"""

from ddra.core.outage_reasons import OUTAGE_REASONS
from ddra.workflows.recovery_limit import EXCEEDED_REASON

RETRYABLE: frozenset[str] = OUTAGE_REASONS  # core/outage_reasons.py, shared with the per-head limit

CRASHED = EXCEEDED_REASON


def allowed(include_crashed: bool) -> frozenset[str]:
    """The reasons a run may be retried for: RETRYABLE, plus CRASHED with --include-crashed."""
    return RETRYABLE | {CRASHED} if include_crashed else RETRYABLE
