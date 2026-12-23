"""Post the hand-over comment (approval/handover.py) at most once per run: a ledger row per
op key, reconciled against our marker on GitHub.

Order, every time (including after a restart): the ledger row says CONFIRMED -> done. Otherwise, under a Postgres
advisory lock on the run, look for our comment by its marker and our bot login: found (a post whose ledger update
was lost) -> CONFIRMED without writing. Otherwise post it and record CONFIRMED.

A failure here never changes the run's ending: GitHub trouble is retried briefly in the step, then recorded on the
ledger row (UNKNOWN or REJECTED). The workflow calls the step again after durable sleeps while it says UNKNOWN.
"""

import base64
import logging
from pathlib import Path

import psycopg
from dbos import DBOS

from ddra.approval import handover
from ddra.core import failpoints
from ddra.core.diff import unified_diff
from ddra.ecosystems import dispatch
from ddra.github.errors import GitHubError, RequestRejectedError
from ddra.github.observe import list_all
from ddra.github.retry import transient_retry
from ddra.publish import ledger
from ddra.publish.ledger import Status
from ddra.sandbox.canonical_tree import CanonicalTree
from ddra.storage import runs
from ddra.storage.db import connect
from ddra.storage.spend_scope import DAILY_CAP
from ddra.workflows import runtime
from ddra.workflows.checkout_steps import read_or_empty
from ddra.workflows.step_trace import annotate, traced

log = logging.getLogger(__name__)


def op_key(run_id: str) -> str:
    return f"{run_id}:handover"


def diff_of(head_dir: str, patch_b64: dict[str, str] | None) -> str | None:
    """The patch against the PR head checkout: None with no patch, "" when the checkout is gone."""
    if not patch_b64:
        return None
    head = Path(head_dir)
    if not head.is_dir():
        return ""
    before = {p: read_or_empty(head / p) for p in patch_b64 if (head / p).is_file()}
    return unified_diff(before, {p: base64.b64decode(d) for p, d in patch_b64.items()})


def search_note(head_dir: str, reason: str) -> str:
    """Why the agent could change no JS or TS file, for the endings where that matters; else "". Read from the
    checkout here, like the diff, so no earlier step records it. A checkout that cannot be read costs only the note."""
    if not (reason in ("protected_edit_attempted", "still_failing", DAILY_CAP) or reason.startswith("agent_")):
        return ""
    try:
        why = dispatch.all_code_refused(CanonicalTree.from_dir(Path(head_dir)).write_refusal)
    except (OSError, ValueError, RecursionError) as exc:
        log.warning("hand-over: the write rule was not read (%s)", type(exc).__name__)
        return ""
    return f"The agent could not change any JS or TS file: {why}." if why is not None else ""


@DBOS.step()
@traced
def handover_comment_step(
    run_id: str,
    repo: str,
    pr: int,
    state: str,
    reason: str,
    head_dir: str,
    patch_b64: dict[str, str] | None = None,
    notice: str = "",
) -> str:
    """Returns the ledger status of the post."""
    rt = runtime.current()
    key = op_key(run_id)
    with connect(rt.database_url) as conn:
        conn.autocommit = True  # every ledger change is durable before the next GitHub call
        entry = ledger.record_comment_intent(conn, op_key=key, run_id=run_id, repo=repo)
        if entry.status is Status.CONFIRMED:
            return entry.status.value
        instance = runs.instance_id(conn, run_id)
        notice = " ".join(part for part in (notice, search_note(head_dir, reason)) if part)
        body = handover.render(run_id, state, reason, diff_of(head_dir, patch_b64), notice, instance)
        error: str | None = None
        try:
            with connect(rt.database_url) as lock_conn, lock_conn.transaction():
                lock_conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"ddra:handover:{run_id}",))
                status = _find_or_post(repo, pr, run_id, instance, body, rt.bot_login)
        except RequestRejectedError as exc:  # the PR is locked, or the App lost access
            status, error = Status.REJECTED, str(exc)[:300]
        except (GitHubError, psycopg.Error) as exc:
            status, error = Status.UNKNOWN, f"{type(exc).__name__}: {exc}"[:300]
        ledger.set_status(conn, key, status, error=error)
    if status is not Status.CONFIRMED:
        log.warning("run %s: hand-over comment not posted (%s)", run_id, status.value)
    annotate(status=status.value)
    return status.value


@transient_retry
def _find_or_post(repo: str, pr: int, run_id: str, instance: str, body: str, author: str | None) -> Status:
    if not author:
        raise ValueError("the service's bot login is required to recognise its own comment (set the App slug)")
    gh = runtime.current().github(repo)
    tag = handover.marker(run_id, instance)  # this run instance's: an earlier run's hand-over is not ours
    for comment in list_all(gh, f"/repos/{repo}/issues/{pr}/comments"):
        login = str((comment.get("user") or {}).get("login", ""))
        if str(comment.get("body", "")).split("\n", 1)[0] == tag and login == author:
            return Status.CONFIRMED  # an earlier post landed; its ledger update was lost
    gh.post(f"/repos/{repo}/issues/{pr}/comments", {"body": body})
    failpoints.failpoint("pr.after_handover_post")  # posted, ledger not updated yet
    return Status.CONFIRMED
