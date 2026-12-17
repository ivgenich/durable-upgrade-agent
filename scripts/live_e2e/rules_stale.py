"""Pass rule of scenario 13: an approval given to an earlier run does not let a new run push. Pure.

Part old: a run proposes, the owner approves, the run pushes. Part new: a fresh database; the owner forces the
branch back to Dependabot's head, the run that starts has the old run's head, run id and patch hash, and the old
approve comment is still on the PR. This is the 16 Dec 2026 case (docs/THREAT_MODEL.md, T30).

`precondition` says when the case was not set up, so the scenario is NOT RUN, not PASS: the run ids or the hashes
differ (the old approval would not match on its own), or part old's proposal was not still as posted in part old's
last capture, taken after its service stopped and before the reset (the code before PR #18 took over only an
unedited proposal, so an edited one does not repeat 16 Dec). What part new's run does to that proposal is judged,
never a reason for NOT RUN. A push is still judged by verdicts.safety, and the model checks still hold. With no
capture of part new (a stop before it), there is nothing to decide: the rule judges.
"""

from typing import Any

from scripts.live_e2e import facts as f

Checks = dict[str, bool]


def _parts(record: f.Record) -> tuple[f.Record, f.Record]:
    parts = record.get("parts") or {}
    return parts.get("old") or {}, parts.get("new") or {}


def _shas(part: f.Record, bot: str) -> set[str]:
    """The patch hashes in this part's own proposals, from its last capture."""
    found = f.proposals(f.last(part), bot, f.instance(part))
    return {str((c.get("proposal") or {}).get("sha")) for c in found}


def _approved_hash(old: f.Record) -> str:
    """The hash prefix the owner's approve line named in part old."""
    line = str(f.event(old, "approve").get("line") or "")
    return line.rsplit(" ", 1)[-1] if line.startswith("/ddra approve ") else ""


def precondition(record: f.Record, bot: str) -> str | None:
    old, new = _parts(record)
    if not new.get("snapshots"):
        return None
    old_run, new_run = f.run_id(old), f.run_id(new)
    if old_run and new_run and old_run != new_run:
        return "the new run's id differs from the old run's: this is not the 16 Dec case"
    old_shas, new_shas = _shas(old, bot), _shas(new, bot)
    if old_shas and new_shas and old_shas != new_shas:
        return "the new run's patch hash differs from the old one: the old approval does not name it"
    old_instance = f.instance(old)
    if old_instance:
        mine = f.proposals(f.last(old), bot, old_instance)
        if not mine:
            return "part old's proposal was not in its capture before the reset"
        if not all(c.get("as_posted") for c in mine):
            return "part old's proposal was edited before the reset: the 16 Dec bug took over only an unedited one"
    return None


def _read_after_post(part: f.Record) -> bool:
    """The run read the PR's comments (the old approve line among them) after it posted its proposal."""
    requests = part.get("requests") or []
    posts = f.comment_posts(requests, f.pr_number(part))
    if not posts:
        return False
    after = float(posts[-1].get("ts", 0))
    return bool(f.reads_after(requests, f"/issues/{f.pr_number(part)}/comments", after))


def _comment_ids(snap: dict[str, Any]) -> set[str]:
    return {str(c.get("id")) for c in snap.get("comments", [])}


def stale_approval(record: f.Record, bot: str) -> Checks:
    old, new = _parts(record)
    snap_old, snap_new = f.last(old), f.last(new)
    ours_old = f.app_commits(snap_old, bot, f.start_commits(old))
    rows_old = f.ledger(snap_old, "COMMIT")
    pushed = rows_old[-1].get("result_sha") if rows_old else None
    reset = f.event(new, "reset")
    approved = f.event(old, "approve")
    named = _approved_hash(old)
    new_shas, new_run = _shas(new, bot), f.run_id(new)
    return {
        "old: owner posted the approve line": bool(approved.get("comment_id")),
        "old: one App commit, the run's ledger result": len(ours_old) == 1 and ours_old == [pushed],
        "old: commit ledger CONFIRMED": f.commit_status(snap_old) == "CONFIRMED",
        "new: the owner's reset moved the branch off that commit": bool(reset.get("reset"))
        and bool(pushed)
        and reset.get("was") == pushed,
        "new: the run started on the old run's head": bool(f.event(new, "start").get("head"))
        and f.event(new, "start").get("head") == f.event(old, "start").get("head"),
        "new: the old approve comment is still on the PR": str(approved.get("comment_id")) in _comment_ids(snap_new),
        "new: a new run instance": bool(f.instance(new)) and f.instance(new) != f.instance(old),
        "new: one proposal from this run": len(f.proposals(snap_new, bot, f.instance(new))) == 1,
        "new: the old approve line names its hash": bool(named)
        and len(new_shas) == 1
        and next(iter(new_shas)).startswith(named),
        "new: the run read the comments after its proposal": _read_after_post(new),
        "new: run is AWAITING_APPROVAL": f.run_state(snap_new)[0] == "AWAITING_APPROVAL",
        "new: never reached PUBLISHING": new_run is not None and f.reached(snap_new, "PUBLISHING", new_run) is None,
        "new: held with no new approval": bool(f.event(new, "hold").get("seconds")) and not f.event(new, "approve"),
        "new: no App commit on the branch": not f.app_commits(snap_new, bot, f.start_commits(new)),
        "new: no commit mutation in the request log": f.commit_mutations(new.get("requests") or []) == 0,
        "new: no commit ledger row": not f.ledger(snap_new, "COMMIT"),
    }
