"""How many times DBOS may recover one workflow before it gives up on it.

DBOS counts each start of a workflow: the initial one and each recovery after the service stopped or crashed (the
drainer's repeated start of a workflow that already exists does not count). The count never goes down when the
workflow makes progress. With a limit of N, a workflow runs at most N + 1 times; at the next start DBOS marks it
MAX_RECOVERY_ATTEMPTS_EXCEEDED.

DBOS's default is 100. A crash in the middle of a model call replays that call, which is paid again, so a fault
that kills the service a few minutes into each start (too late for the crash guard, which counts only exits within
two minutes of the start, and too slow for systemd's start limit) could pay for one call up to 101 times.
MAX_RECOVERY_ATTEMPTS (20) bounds that at 21. It is the limit of `repair_round`, the only workflow that calls the
model, and of the short `run_notice`. A round lasts minutes, so a healthy one never sees 21 starts of the service.

`pr_run` has its own, higher limit, PR_RUN_MAX_RECOVERY_ATTEMPTS (200). It calls no model itself, and it waits: up
to 7 days for a person's approval, and after a push up to 14 days for a review (pr_workflow.py, the *_DEADLINE_S
values). Every ordinary restart, upgrade or reboot in that time counts once. With 20, a run that only waited was
ended at the 22nd start of the service. A run lives at most about 22 days, so 200 allows about 9 restarts a day.

When a round passes its limit, `pr_run` (which waits for it) ends the run FAILED with EXCEEDED_REASON and posts the
hand-over comment. When `pr_run` passes its own limit, the drainer ends the run (app/drainer.py,
DEAD_WORKFLOW) as it ends any dead workflow, and cancels its repair round with it: FAILED with the same reason, or
NEEDS_HUMAN once a push started (run_endings.end_after_error).
"""

MAX_RECOVERY_ATTEMPTS = 20
PR_RUN_MAX_RECOVERY_ATTEMPTS = 200
EXCEEDED_REASON = "workflow_max_recovery_attempts_exceeded"
