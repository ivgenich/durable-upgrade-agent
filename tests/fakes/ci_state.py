"""In-memory CI results and collaborator roles (kept apart from github_state.py to keep files small)."""

from dataclasses import dataclass


@dataclass
class CheckRun:
    id: int
    name: str
    status: str  # queued | in_progress | completed
    conclusion: str | None  # success | failure | neutral | cancelled | skipped | timed_out | action_required


@dataclass
class CommitStatus:
    id: int
    context: str
    state: str  # pending | success | failure | error


# role_name -> the legacy `permission` value GitHub reports alongside it
ROLE_TO_PERMISSION = {
    "admin": "admin",
    "maintain": "write",
    "write": "write",
    "triage": "read",
    "read": "read",
    "none": "none",
}
