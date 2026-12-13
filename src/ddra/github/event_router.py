"""Decide what a webhook delivery means for us. Pure function: no I/O, so every rule is unit-tested."""

from dataclasses import dataclass
from typing import Any, Literal

UPDATE_BOTS = frozenset({"dependabot[bot]", "renovate[bot]"})

Action = Literal["start_run", "wake_run", "ignore"]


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
        case "check_suite" | "check_run" | "pull_request_review" | "issue_comment" | "workflow_run":
            # Anything that can change what a waiting run sees just wakes it; the run re-reads GitHub itself.
            return Decision("wake_run", event, repo)
        case _:
            return Decision("ignore", f"event {event}", repo)


def _pull_request(repo: str, payload: dict[str, Any], is_our_commit: bool) -> Decision:
    pr = payload.get("pull_request", {})
    number = pr.get("number")
    head = pr.get("head", {}).get("sha")
    author = pr.get("user", {}).get("login", "")
    action = payload.get("action")
    if author not in UPDATE_BOTS:
        return Decision("ignore", f"author {author} is not an update bot", repo, number, head)
    if pr.get("head", {}).get("repo", {}).get("full_name") != repo:
        return Decision("ignore", "head branch is in a fork", repo, number, head)
    if action in ("closed", "edited", "labeled"):
        return Decision("wake_run", f"pull_request.{action}", repo, number, head)
    if action not in ("opened", "synchronize", "reopened"):
        return Decision("ignore", f"pull_request.{action}", repo, number, head)
    # reopened starts a run like opened: the processor wakes the active run instead if the PR still has one.
    if is_our_commit:
        return Decision("wake_run", "head is our own commit", repo, number, head)
    return Decision("start_run", f"pull_request.{action}", repo, number, head)
