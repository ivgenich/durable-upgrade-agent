"""How many times DBOS may recover one workflow before it gives up on it.

DBOS counts each start of a workflow: the initial one and each recovery after the service stopped or crashed (the
drainer's repeated start of a workflow that already exists does not count). The count never goes down when the
workflow makes progress. With a limit of N, a workflow runs at most N + 1 times; at the next start DBOS marks it
MAX_RECOVERY_ATTEMPTS_EXCEEDED, and the drainer ends its run (app/drainer.py, DEAD_WORKFLOW) as it ends any dead
workflow, and cancels its repair round with it.

DBOS's default is 100. A crash in the middle of a model call replays that call, which is paid again, so a fault
that kills the service a few minutes into each start (too late for the crash guard, which counts only exits within
two minutes of the start, and too slow for systemd's start limit) could pay for one call up to 101 times. 20 bounds
that at 21. It is still far above what a healthy run sees: a run lives at most about 8 days (a 7-day approval wait
plus its work), and each restart of the service in that time counts once.
"""

MAX_RECOVERY_ATTEMPTS = 20
