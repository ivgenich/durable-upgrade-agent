"""Which comments on a lane's PR belong to this scenario's run: the run row's instance id decides, not the run id.

Each scenario runs on a fresh database, and the run id is deterministic (storage/runs.run_id_for: the repo, the
PR, the head; generation 0 on a fresh database). Two scenarios on the same PR and head therefore share one run id.
The run row's random instance id (repair_runs.instance_id) differs, and the service writes it into the proposal
marker (approval/proposal.marker). The outcome edit puts its own marker on top but keeps the proposal below it
unchanged, so the proposal marker is still in the body. A comment body is the App's own text here; only the parsed
marker and the opening line are kept.
"""

import re
from typing import Any

PROPOSAL = re.compile(
    r"^<!-- ddra:proposal run=(?P<run>\S+) sha=(?P<sha>[0-9a-f]{64}) instance=(?P<instance>[0-9a-z]{8,64}) -->$",
    re.MULTILINE,
)
OPENING = "<!-- ddra:proposal "


def marker(body: str) -> dict[str, str] | None:
    """The proposal marker anywhere in the body (run, sha, instance), or None."""
    found = PROPOSAL.search(body or "")
    return found.groupdict() if found else None


def view(comment: dict[str, Any]) -> dict[str, Any]:
    """A GitHub comment as the matrix keeps it: id, author, time, opening line, the proposal marker if any, and
    whether the proposal is still as posted (no outcome on top)."""
    body = str(comment.get("body") or "")
    lines = body.strip().splitlines()
    return {
        "id": comment["id"],
        "user": (comment.get("user") or {}).get("login"),
        "created_at": comment.get("created_at"),
        "first_line": lines[0][:200] if lines else "",
        "proposal": marker(body),
        "as_posted": body.startswith(OPENING),
    }


def proposals(comments: list[dict[str, Any]], bot: str, instance: str | None) -> list[dict[str, Any]]:
    """The App's proposal comments of this run instance (as posted or outcome-edited); none without an instance."""
    if not instance:
        return []
    return [c for c in comments if c.get("user") == bot and (c.get("proposal") or {}).get("instance") == instance]
