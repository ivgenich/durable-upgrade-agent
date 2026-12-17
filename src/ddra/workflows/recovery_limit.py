"""How many times DBOS may start one workflow before it gives up on it.

DBOS counts every start of a workflow: the first one and each recovery after the service stopped or crashed. The
count never goes down when the workflow makes progress. Past the limit DBOS marks the workflow
MAX_RECOVERY_ATTEMPTS_EXCEEDED, and the drainer ends its run (app/drainer.py, DEAD_WORKFLOW) as it ends any dead
workflow.

DBOS's default is 100. A crash in the middle of a model call replays that call, which is paid again, so a fault
that kills the service a few minutes into each start (too late for the crash guard, which counts only exits within
two minutes of the start) could pay for one call up to 100 times. 20 bounds that. It is still far above what a
healthy run sees: a run lives at most about 8 days (a 7-day approval wait plus its work), and each restart of the
service in that time counts once.
"""

MAX_RECOVERY_ATTEMPTS = 20
