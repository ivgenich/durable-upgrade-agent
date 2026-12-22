"""The run's state as a GitHub check run on the PR (off unless DDRA_STATUS_CHECK=true).

A reconciler outside the workflow: it reads the run's state from Postgres and makes the check on GitHub match. A run
never waits for it, and no error here changes a run. docs/ARCHITECTURE.md, "The status check".

- view.py: what the check says for a state (fixed text). targets.py: which commits carry a check.
- api.py: the GitHub calls. records.py: what was written, in audit_events. sync.py: one run.
- backoff.py: when to try again. reconciler.py: one pass over the runs. The loop: app/status_check_loop.py.
"""
