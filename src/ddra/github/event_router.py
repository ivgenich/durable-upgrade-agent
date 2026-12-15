"""Decide what a webhook delivery means for us. Pure function: no I/O, so every rule is unit-tested."""

from dataclasses import dataclass
from typing import Any, Literal

UPDATE_BOTS = frozenset({"dependabot[bot]", "renovate[bot]"})

Action = Literal["start_run", "wake_run", "ignore"]
FORK = "head branch is in a fork"


@dataclass(frozen=True)
class Decision:
    action: Action
    reason: str
    repo: str = ""
    pr_number: int | None = None
    head_sha: str | None = None


def route(event: str, payload: dict[str, Any], *, is_our_commit: bool = False) -> Decision:
    repo = str(payload.get("repository", {}).get("full_name", ""))
    match event:
        case "pull_request":
            return _pull_request(repo, payload, is_our_commit)
        case "issue_comment":
            # A comment wakes only the run of the PR it is on; a comment on a plain issue wakes nothing.
            issue = payload.get("issue") or {}
            if not issue.get("pull_request"):
                return Decision("ignore", "comment on an issue, not a PR", repo)
            return Decision("wake_run", event, repo, _number(issue))
        case "pull_request_review":
            return Decision("wake_run", event, repo, _number(payload.get("pull_request") or {}))
        case "check_suite" | "check_run" | "workflow_run":
            # CI events: the processor finds the run by the PRs or head sha the payload names.
            return Decision("wake_run", event, repo)
        case _:
            return Decision("ignore", f"event {event}", repo)


def _number(obj: dict[str, Any]) -> int | None:
    number = obj.get("number")
    return number if isinstance(number, int) else None


def refusal(repo: str, pr: dict[str, Any]) -> str | None:
    """Why we never work on this pull request (a webhook's `pull_request` or the REST pull object), or None.
    Only update-bot PRs whose head branch is in the repository itself: a fork PR's branch name would otherwise
    name a same-named branch of the base repository as the push target."""
    author = (pr.get("user") or {}).get("login", "")
    if author not in UPDATE_BOTS:
        return f"author {author} is not an update bot"
    if ((pr.get("head") or {}).get("repo") or {}).get("full_name") != repo:
        return FORK
    return None


def refusal_code(repo: str, pr: dict[str, Any]) -> str | None:
    """`refusal` as a run reason code: `fork_pr`, `not_a_bump_pr`, or None."""
    why = refusal(repo, pr)
    if why is None:
        return None
    return "fork_pr" if why == FORK else "not_a_bump_pr"


def _pull_request(repo: str, payload: dict[str, Any], is_our_commit: bool) -> Decision:
    pr = payload.get("pull_request", {})
    number = pr.get("number")
    head = pr.get("head", {}).get("sha")
    action = payload.get("action")
    if (why := refusal(repo, pr)) is not None:
        return Decision("ignore", why, repo, number, head)
    # auto_merge_enabled wakes the run so it reads the PR now and hands over (`auto_merge_enabled`), rather than at
    # its next poll (up to 15 minutes under ddra-serve) while GitHub may merge on green.
    if action in ("closed", "edited", "labeled", "auto_merge_enabled"):
        return Decision("wake_run", f"pull_request.{action}", repo, number, head)
    if action not in ("opened", "synchronize", "reopened"):
        return Decision("ignore", f"pull_request.{action}", repo, number, head)
    # reopened starts a run like opened: the processor wakes the active run instead if the PR still has one.
    if is_our_commit:
        return Decision("wake_run", "head is our own commit", repo, number, head)
    return Decision("start_run", f"pull_request.{action}", repo, number, head)
