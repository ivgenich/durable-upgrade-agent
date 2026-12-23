"""Read the human decision on a proposal back from GitHub (never from a webhook payload, threat T1).

An approval counts only if it names the current patch hash (12+ hex prefix), comes from a human with
admin/maintain/write access (and, when the repo has an approver list, one on that list), is posted after the
proposal comment, and the PR head is still the head the patch was built on. The proposal comment is the one this run
instance posted (its marker names the run row's instance id, approval/proposal.py), so "after the proposal" means
after this run's own proposal: a reply to a proposal an earlier run posted, even under the same run id and hash, is
older and does not count. GitHub keeps created_at on an edit, so an old comment edited into a command later is still
older. The same holds for `/ddra reject`, and for the re-check right before the push (it reads the same comment).
The first valid command after the proposal decides. With `last_wins` (the re-check just before the push, R1-03) the
last valid command decides instead, so a `/ddra reject` after an approval stops the push, and an approval whose
comment was deleted, or whose writer lost write access, no longer counts.

With `deadline_s`, an approval counts only if GitHub dated it at or before the proposal comment's created_at plus
`deadline_s` (both timestamps from GitHub's clock). An approval posted while the service was down, after the
deadline, is ignored, so the wait ends as a timeout instead of pushing on restart. A late reject still counts.

A PR with more comments than are read (observe.MAX_PAGES pages) has no decision at all: the newest ones are missing,
and one of them may be a reject.

An approval comment edited or hidden after it was posted never counts: any writer can edit another user's comment,
and GitHub's REST API does not say who did. An edited reject still counts: it only stops a push.
"""

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Literal

from ddra.approval import shapes
from ddra.approval.proposal import HASH_PREFIX_MIN
from ddra.github.client import GitHubClient
from ddra.github.event_router import author_refusal
from ddra.github.observe import ListCutError, list_all
from ddra.github.permissions import WRITE_ROLES, can_write

__all__ = ["WRITE_ROLES", "Decision", "can_write", "find_decision"]

Kind = Literal["approved", "rejected", "pending", "stale"]
_APPROVE_RE = re.compile(rf"/ddra approve ([0-9a-fA-F]{{{HASH_PREFIX_MIN},64}})")
_REJECT_RE = re.compile(r"/ddra reject(?:\s.*)?", re.DOTALL)
# How a "stale" reason starts: the workflow picks its ending by these (workflows/pr_workflow.py), never by other text.
STALE_HEAD_MOVED = "PR head moved to "
STALE_NOT_OPEN = "PR is "
STALE_PROPOSAL = "proposal comment missing"
STALE_AUTHOR = "PR author "  # workflows/push_check.py, right before a write
STALE_COMMENTS = "too many comments"


@dataclass(frozen=True)
class Decision:
    kind: Kind
    by: str | None = None
    by_id: int | None = None  # GitHub's user id: a login can change hands, an id cannot
    reason: str = ""
    ignored: tuple[str, ...] = field(default=())  # commands that did not count, and why


def _login(comment: dict[str, Any]) -> str:
    return str((comment.get("user") or {}).get("login", ""))


def _user_id(comment: dict[str, Any]) -> int | None:
    found = (comment.get("user") or {}).get("id")
    return found if isinstance(found, int) and not isinstance(found, bool) else None


def _edited(comment: dict[str, Any]) -> bool:
    """True if GitHub's updated_at is not its created_at. Any writer can edit another user's comment, and REST does
    not say who edited it, so an edited approval could be someone else's words under the approver's name. Hiding
    (minimizing) a comment moves updated_at too, so a hidden approval is refused as well: that fails safe. An edit
    within the same second as the post keeps the two equal and is not caught; GraphQL lastEditedAt would close
    that. A missing updated_at counts as not edited; GitHub always sends it."""
    updated = comment.get("updated_at")
    return updated is not None and updated != comment.get("created_at")


def _is_bot(comment: dict[str, Any]) -> bool:
    return (comment.get("user") or {}).get("type") == "Bot" or _login(comment).endswith("[bot]")


def _order(comment: dict[str, Any]) -> tuple[str, int]:
    return str(comment.get("created_at", "")), int(comment["id"])


def _command(body: str, patch_sha256: str) -> tuple[Kind, str] | None:
    """('approved' | 'rejected', '') for a valid command, ('pending', why) for one that does not count."""
    text = body.strip()
    if found := _APPROVE_RE.fullmatch(text):
        prefix = found.group(1).lower()
        if patch_sha256.lower().startswith(prefix):
            return "approved", ""
        return "pending", f"hash {prefix} is not current"
    if _REJECT_RE.fullmatch(text):
        return "rejected", ""
    if text.startswith("/ddra "):
        return "pending", "not a recognised command"
    return None


def find_decision(
    gh: GitHubClient,
    repo: str,
    pr: int,
    *,
    proposal_comment_id: int,
    patch_sha256: str,
    expected_head: str,
    last_wins: bool = False,
    deadline_s: float | None = None,
    approvers: frozenset[int] | None = None,
    bots: frozenset[str] | None = None,
) -> Decision:
    """`approvers`: the user ids on the repo's approver list (core/repo_settings.py), or None for any writer. It
    narrows who may approve; an empty set means nobody may (the repo is no longer listed). A reject from any writer
    still counts, since it only stops a push. `bots`: the repo's update bots; when the PR's author is not one (its bot
    was taken off the operator's list), nobody may approve either. None: not checked."""
    pull = gh.get(f"/repos/{repo}/pulls/{pr}")
    head = shapes.pull_head(pull, f"/repos/{repo}/pulls/{pr}")
    if head != expected_head:
        return Decision("stale", reason=f"{STALE_HEAD_MOVED}{head}")
    if pull.get("state", "open") != "open":
        return Decision("stale", reason=f"{STALE_NOT_OPEN}{pull.get('state')}")
    unlisted = "the repo is no longer listed"
    if bots is not None and author_refusal(pull, bots) is not None:
        approvers, unlisted = frozenset(), "the PR's author is not an update bot of this repo"
    path = f"/repos/{repo}/issues/{pr}/comments"
    try:
        listed = list(list_all(gh, path, cut=True))
    except ListCutError as exc:  # GitHub lists the oldest in front: a reject past the cut would go unseen
        return Decision("stale", reason=f"{STALE_COMMENTS}: {exc}")
    comments = sorted(shapes.comments(listed, path), key=_order)
    proposal = next((c for c in comments if int(c["id"]) == proposal_comment_id), None)
    first_line = str((proposal or {}).get("body", "")).split("\n", 1)[0]
    names_patch = first_line.startswith("<!-- ddra:proposal ") and f" sha={patch_sha256} " in first_line
    if proposal is None or not names_patch:
        return Decision("stale", reason=f"{STALE_PROPOSAL} or no longer names this patch")
    ignored: list[str] = []
    writers: dict[str, bool] = {}
    decided: Decision | None = None
    for comment in comments:
        parsed = _command(str(comment.get("body", "")), patch_sha256)
        if parsed is None or comment is proposal:
            continue
        who, (kind, why) = _login(comment), parsed
        if _is_bot(comment):
            why = "bots cannot decide"
        elif _order(comment) <= _order(proposal):
            why = "posted before the proposal"
        elif kind == "approved" and deadline_s is not None and _late(comment, proposal, deadline_s):
            why = "posted after the approval deadline"
        elif kind == "approved" and _edited(comment):
            why = "edited or hidden after it was posted (post a new comment to approve)"
        elif kind == "approved" and approvers is not None and _user_id(comment) not in approvers:
            why = "not on the repo's approver list" if approvers else f"{unlisted}: nobody may approve"
        elif kind != "pending" and not _writer(writers, gh, repo, who):
            why = "no write access"
        if kind == "pending" or why:
            ignored.append(f"comment {comment['id']} by {who}: {why}")
            continue
        decided = Decision(
            kind, by=who, by_id=_user_id(comment), reason=f"comment {comment['id']}", ignored=tuple(ignored)
        )
        if not last_wins:
            return decided
    return decided or Decision("pending", reason="no valid approval yet", ignored=tuple(ignored))


def _late(comment: dict[str, Any], proposal: dict[str, Any], deadline_s: float) -> bool:
    """True if `comment` is dated after the proposal's created_at + deadline_s; an unreadable date counts as late.
    The comment's date is the later of created_at and updated_at: GitHub keeps created_at on an edit, so a comment
    posted in time and edited into an approval after the deadline is late (V-H1)."""
    try:
        at = max(
            datetime.fromisoformat(str(comment.get(k) or comment.get("created_at")))
            for k in ("created_at", "updated_at")
        )
        start = datetime.fromisoformat(str(proposal.get("created_at")))
        return at > start + timedelta(seconds=deadline_s)
    except ValueError, TypeError:
        return True


def _writer(cache: dict[str, bool], gh: Any, repo: str, who: str) -> bool:
    """One permission lookup per login per check (setdefault would call GitHub every time)."""
    if who not in cache:
        cache[who] = can_write(gh, repo, who)
    return cache[who]
