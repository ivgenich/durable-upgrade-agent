"""Bring one run's checks on GitHub in line with its state. Writes only what differs.

Safe to repeat after a crash at any point: the check carries the run id (`external_id`), so a check that was made but
not recorded is found and taken, never made twice by one process at a time (the reconciler's lock).
"""

from dataclasses import replace

from ddra.core.states import TERMINAL
from ddra.github.client import GitHubClient
from ddra.status_check import api, records
from ddra.status_check.records import DueRun, Written, is_open
from ddra.status_check.targets import Target
from ddra.storage.db import Conn


def stale(run: DueRun, wanted: list[Target]) -> list[Target]:
    """The targets whose last recorded write is not what the check should say now."""
    return [t for t in wanted if (w := run.written.get(t.sha)) is None or w.key != t.view.key]


def still_open(run: DueRun, wanted: list[Target]) -> list[Target]:
    """The targets to try again slowly: GitHub refused to close the check, and it is still open. Only an existing check
    is closed: with none there, nothing is open and none is made."""
    return [
        replace(t, create=False)
        for t in wanted
        if (w := run.written.get(t.sha)) is not None and w.left_open and w.key == t.view.key and t.view.completed
    ]


def write(
    conn: Conn, gh: GitHubClient, app_id: int, run: DueRun, target: Target, *, proposal: int | None, last: bool
) -> None:
    """One target: GitHub, then the record. `last`: no other target of the run is left to write."""
    check_id = _apply(gh, app_id, run, target)
    _record(conn, run, target, check_id, proposal=proposal, last=last)


def give_up(conn: Conn, run: DueRun, target: Target, *, proposal: int | None, last: bool) -> bool:
    """GitHub refused this write several times: leave it until the check should say something else. True: it was to
    close a check that is still open, so the run is not final and `still_open` names the target from now on.

    The check's id is forgotten: the check may be deleted or belong to an App used before. The next write then looks
    for the check on GitHub, and makes one if there is none."""
    left_open = target.view.completed and is_open(run.written.get(target.sha))
    _record(conn, run, target, None, proposal=proposal, last=last and not left_open, refused=True)
    return left_open


def _record(
    conn: Conn, run: DueRun, t: Target, check_id: int | None, *, proposal: int | None, last: bool, refused: bool = False
) -> None:
    written = Written(t.sha, t.view.key, check_id, t.view.completed, proposal)
    final = last and run.state in TERMINAL
    records.record(conn, run.run_id, written, title=t.view.title, final=final, refused=refused)


def _apply(gh: GitHubClient, app_id: int, run: DueRun, t: Target) -> int | None:
    """The id of the check that now says it, or None when there is none and none may be made."""
    before = run.written.get(t.sha)
    if before is not None and before.check_id is not None and not before.completed and not t.view.completed:
        api.update(gh, run.repo, before.check_id, t.view)  # the usual step from one state to the next: one call
        return before.check_id
    mine = api.find(gh, run.repo, t.sha, app_id, run.run_id)
    # Closing: every check of this run on the commit, so a double left by an unclear answer does not stay open.
    # Opening: only one still open. A closed check is not opened again (GitHub documents no way back); a new one is
    # made, and GitHub shows the newest of a name.
    chosen = mine if t.view.completed else [c for c in mine if not c.completed][:1]
    for check in chosen:
        if check.shown != api.content(t.view):
            api.update(gh, run.repo, check.id, t.view)
    if chosen:
        return chosen[0].id
    return api.create(gh, run.repo, t.sha, run.run_id, t.view) if t.create else None
