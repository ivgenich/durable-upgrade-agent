"""What the reconciler reads and keeps in Postgres: the runs whose check may be out of date, and what it last wrote.

What was written is an audit event (`status_check`) of the run, so no table is added. The latest event per commit
counts. An event is written after GitHub answered: a crash in between leaves none, and the next pass finds the check
on GitHub by its external id.
"""

import json
from dataclasses import dataclass, field
from typing import Any

from ddra.core.states import State
from ddra.storage.db import Conn

AUDIT = "status_check"
NEW_WINDOW_S = 24 * 3600.0  # a run that ended longer ago than this and never had a check gets none
OPEN_WINDOW_S = 7 * 24 * 3600.0  # after this, a check that could not be closed is left as it is


@dataclass(frozen=True)
class Written:
    """The last write to one commit's check. `check_id` None: there was no check to update, or GitHub refused."""

    sha: str
    key: str
    check_id: int | None
    completed: bool
    proposal: int | None = None
    left_open: bool = False  # GitHub refused the write, and a check we wrote before is still open there


@dataclass(frozen=True)
class DueRun:
    run_id: str
    repo: str
    pr_number: int
    initial_head: str
    state: State
    reason: str | None
    our_commit: str | None  # the commit this run pushed, once the ledger has it CONFIRMED
    newer_run: bool = False  # the run ended, and the PR has had another one since
    written: dict[str, Written] = field(default_factory=dict)  # by commit

    @property
    def proposal(self) -> int | None:
        return next((w.proposal for w in self.written.values() if w.proposal is not None), None)


# Active runs, and ended ones whose last state is not on GitHub yet (no `final` event), oldest change in front.
_DUE = """
SELECT r.run_id, r.repo, r.pr_number, r.initial_head_sha, r.state, r.reason_code,
       (SELECT l.result_sha FROM action_ledger l
         WHERE l.run_id = r.run_id AND l.kind = 'COMMIT' AND l.status = 'CONFIRMED' AND l.result_sha IS NOT NULL
         ORDER BY l.created_at DESC LIMIT 1),
       r.terminal AND EXISTS (SELECT 1 FROM repair_runs n
                               WHERE lower(n.repo) = lower(r.repo) AND n.pr_number = r.pr_number
                                 AND n.created_at > r.created_at)
  FROM repair_runs r
 WHERE NOT r.terminal
    OR (r.updated_at > now() - make_interval(secs => %(open)s)
        AND NOT EXISTS (SELECT 1 FROM audit_events a
                         WHERE a.run_id = r.run_id AND a.kind = %(kind)s AND a.data->>'final' = 'true')
        AND (r.updated_at > now() - make_interval(secs => %(new)s)
             OR EXISTS (SELECT 1 FROM audit_events a WHERE a.run_id = r.run_id AND a.kind = %(kind)s)))
 ORDER BY r.updated_at, r.run_id
"""


def due(conn: Conn) -> list[DueRun]:
    rows = conn.execute(_DUE, {"kind": AUDIT, "new": NEW_WINDOW_S, "open": OPEN_WINDOW_S}).fetchall()
    written = _written(conn, [str(r[0]) for r in rows])
    return [
        DueRun(
            run_id=str(run_id),
            repo=str(repo),
            pr_number=int(str(number)),
            initial_head=str(head),
            state=State(str(state)),
            reason=None if reason is None else str(reason),
            our_commit=None if ours is None else str(ours),
            newer_run=bool(newer),
            written=written.get(str(run_id), {}),
        )
        for run_id, repo, number, head, state, reason, ours, newer in rows
    ]


def _written(conn: Conn, run_ids: list[str]) -> dict[str, dict[str, Written]]:
    rows = conn.execute(
        "SELECT run_id, data FROM audit_events WHERE run_id = ANY(%s) AND kind = %s ORDER BY id", (run_ids, AUDIT)
    ).fetchall()
    out: dict[str, dict[str, Written]] = {}
    for run_id, data in rows:
        assert isinstance(data, dict)
        of_run = out.setdefault(str(run_id), {})
        sha = data["sha"]
        left_open = bool(data.get("refused")) and is_open(of_run.get(sha))
        w = Written(sha, data["key"], data["check_id"], data["completed"], data["proposal"], left_open)
        of_run[sha] = w  # a later event replaces an earlier one
    return out


def is_open(before: Written | None) -> bool:
    """Is a check of ours open on the commit, as far as the records say? A refused write changes nothing on GitHub, so
    what was true before it still is."""
    return before is not None and (before.left_open or (before.check_id is not None and not before.completed))


def record(conn: Conn, run_id: str, written: Written, *, title: str, final: bool, refused: bool = False) -> None:
    """`final`: the run ended and nothing is left to write, so the run is not read again. `refused`: GitHub refused
    the write several times. It is tried again when the state changes, and slowly if it was to close an open check."""
    data: dict[str, Any] = {
        "sha": written.sha,
        "key": written.key,
        "check_id": written.check_id,
        "completed": written.completed,
        "proposal": written.proposal,
        "title": title,
        "final": final,
    }
    if refused:
        data["refused"] = True
    with conn.transaction():
        conn.execute(
            "INSERT INTO audit_events (run_id, kind, data) VALUES (%s, %s, %s)", (run_id, AUDIT, json.dumps(data))
        )
