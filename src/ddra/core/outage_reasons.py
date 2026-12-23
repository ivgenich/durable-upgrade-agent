"""The FAILED reasons an outage gives a run: a wait that ran out (workflows/durable_retry.py), a model API
that refused the operator's key, account or model id (workflows/model_refusal.py), a lost database connection
(workflows/pr_workflow.py), or a workflow version retired by an upgrade (app/drainer.py). None says anything about
the PR itself.

`ddra-admin runs retry` restarts runs that ended this way (admin/retry_reasons.py), and such runs do not count
toward a head's MAX_RUNS_PER_HEAD (storage/head_runs.py).
"""

OUTAGE_REASONS: frozenset[str] = frozenset(
    {
        "service_unavailable",
        "model_unavailable",
        "model_refused",
        "github_unavailable",
        "docker_unavailable",
        "database_unavailable",
        "workflow_version_retired",
    }
)
