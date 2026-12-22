"""In-memory CI results and collaborator roles (kept apart from github_state.py to keep files small)."""

from dataclasses import dataclass, field

CI_APP = 15368  # GitHub Actions' App id, on every check a workflow job makes
OWN_APP = 424242  # our App's id in the fake


@dataclass
class CheckRun:
    id: int
    name: str
    status: str  # queued | in_progress | completed
    conclusion: str | None  # success | failure | neutral | cancelled | skipped | timed_out | action_required
    app_id: int = CI_APP
    external_id: str = ""
    details_url: str = ""
    output: dict[str, str | None] = field(default_factory=lambda: {"title": None, "summary": None})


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
