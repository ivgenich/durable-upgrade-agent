"""How many runs a PR's head has had, as the per-head limit (storage/reopen_guard.MAX_RUNS_PER_HEAD) counts them.

A run an outage ended FAILED (core/outage_reasons.py) is left out: the outage said nothing about the PR, so it
should not use up the head's runs for a person's reopen or for `ddra-admin runs retry`. Every other run counts,
a crash loop included. The generation in a run's id (storage/runs.create) still counts every run.
"""

from ddra.core.outage_reasons import OUTAGE_REASONS
from ddra.core.states import State
from ddra.storage.db import Conn

_COUNTED = (
    "SELECT count(*) FROM repair_runs WHERE lower(repo) = lower(%(repo)s) AND pr_number = %(pr)s"
    " AND initial_head_sha = %(head)s"
    " AND NOT (state = %(failed)s AND coalesce(reason_code, '') = ANY(%(outage)s))"
)


def counted(conn: Conn, repo: str, pr_number: int, head_sha: str) -> int:
    params = {"repo": repo, "pr": pr_number, "head": head_sha, "failed": State.FAILED.value}
    row = conn.execute(_COUNTED, {**params, "outage": sorted(OUTAGE_REASONS)}).fetchone()
    return int(str(row[0])) if row else 0
