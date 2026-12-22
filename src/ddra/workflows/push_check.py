"""The last read before each write of our commit: is the PR still open, and still an update bot's?

It runs inside publish_step, so it adds no DBOS step. Under approve_first the workflow also reads the approval again
before each retry (pr_workflow._publish); under a recorded `auto` there is no approval, and without this a retry up to
24 hours later would write to a PR that was closed, or whose bot was taken off the operator's list, in the meantime.
"""

from ddra.approval import shapes
from ddra.approval.decision import STALE_AUTHOR, STALE_NOT_OPEN
from ddra.github.client import GitHubClient
from ddra.github.event_router import author_refusal


def why_not(gh: GitHubClient, repo: str, number: int, bots: frozenset[str]) -> str | None:
    """None: the write may go out. Else a "stale" reason (approval/decision.py), which picks the run's ending. A PR
    GitHub does not show clearly raises UnclearResponseError: the step then answers UNKNOWN and nothing is written."""
    path = f"/repos/{repo}/pulls/{number}"
    pull = gh.get(path)
    shapes.pull_head(pull, path)
    if (state := pull.get("state", "open")) != "open":
        return f"{STALE_NOT_OPEN}{state}"
    if author_refusal(pull, bots) is not None:
        return f"{STALE_AUTHOR}is not an update bot of this repo"
    return None
