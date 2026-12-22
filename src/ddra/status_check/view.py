"""What the check says for each run state. Fixed text only: no model text, no repo content, no file path.

Two decisions:
- `success` is never used, not even when CI is green and a person approved the PR. A green mark from ddra would read
  as "the patch is right", which only the approver can say.
- Every ending is `neutral`. `failure`, `cancelled` and `action_required` would block a merge where the check is
  required, and would show the PR as broken because of the service's own trouble. GitHub counts `neutral` as passing
  for a required check, so a run that ended never holds the PR.
"""

import hashlib
from dataclasses import dataclass

from ddra.approval.next_steps import NEXT_STEP
from ddra.core.states import TERMINAL, State

NAME = "ddra repair run"
CONCLUSION = "neutral"  # the only conclusion ddra writes

NOT_A_VERDICT = (
    "This check only shows where the repair run is. It does not say that the patch is right, and it approves nothing: "
    "a person approves by replying to the proposal comment on the PR."
)

TITLES: dict[State, str] = {
    State.RECEIVED: "Waiting to start",
    State.PREFLIGHT: "Reading the pull request",
    State.REPAIRING: "Working on a repair",
    State.VERIFYING: "Running the checks on the proposed change",
    State.AWAITING_APPROVAL: "Waiting for a person to decide on the proposal",
    State.PUBLISHING: "Pushing the commit",
    State.AWAITING_CI: "Commit pushed, waiting for CI",
    State.AWAITING_REVIEW: "Commit pushed, waiting for a review",
    State.APPROVED_AWAITING_HUMAN_MERGE: "Run ended: merging is up to a person",
    State.NEEDS_HUMAN: "Run ended: handed to a person",
    State.FAILED: "Run ended: the service hit an error",
    State.SUPERSEDED: "Run ended: the PR's head moved on",
    State.CANCELLED: "Run ended: the PR is no longer open",
}
# A NEEDS_HUMAN ending the state's own title would leave unclear.
REASON_TITLES = {"rejected_by_human": "Run ended: a person rejected the proposal"}
MOVED_TITLE = "Commit pushed: see the check on the new commit"
UNLISTED_TITLE = "This repository is not on the service's list"
UNLISTED_TEXT = "The operator took this repository off the service's list, so this check is no longer kept up to date."

_AGENT_REASONS = frozenset({"agent_refusal", "agent_budget", "agent_max_tokens", "agent_error", "agent_install_failed"})
_INTERNAL_ERROR = "internal_error"  # recorded as internal_error:<exception type>; the type is not shown


@dataclass(frozen=True)
class View:
    status: str  # queued | in_progress | completed
    title: str
    summary: str
    details_url: str

    @property
    def completed(self) -> bool:
        return self.status == "completed"

    @property
    def key(self) -> str:
        """Names this content: a check is written only when the key differs from the last one written."""
        parts = "\0".join((self.status, self.title, self.summary, self.details_url))
        return hashlib.sha256(parts.encode()).hexdigest()[:16]


def shown_reason(reason: str | None) -> str | None:
    """The reason code if it is one of ours, else None: a string we do not know never reaches GitHub."""
    if not reason:
        return None
    if reason.partition(":")[0] == _INTERNAL_ERROR:
        return _INTERNAL_ERROR
    return reason if reason in NEXT_STEP or reason in _AGENT_REASONS else None


def of_state(state: State, reason: str | None, pr_url: str, proposal_url: str | None) -> View:
    ended = state in TERMINAL
    lines = []
    if ended and (code := shown_reason(reason)) is not None:
        lines.append(f"Reason: `{code}`")
    if proposal_url is not None:
        lines.append(f"[Open the proposal comment]({proposal_url})")
    elif ended:
        lines.append("This check has no proposal to link to.")
    lines.append(NOT_A_VERDICT)
    title = REASON_TITLES.get(reason or "", TITLES[state]) if ended else TITLES[state]
    status = "completed" if ended else "queued" if state is State.RECEIVED else "in_progress"
    return View(status, title, "\n\n".join(lines), proposal_url or pr_url)


def moved(pr_url: str) -> View:
    """The check on the bot's commit, once ours is pushed: closed, and it points to the new one."""
    return View("completed", MOVED_TITLE, NOT_A_VERDICT, pr_url)


def unlisted(pr_url: str) -> View:
    return View("completed", UNLISTED_TITLE, f"{UNLISTED_TEXT}\n\n{NOT_A_VERDICT}", pr_url)
