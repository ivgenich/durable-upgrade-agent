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
    name a same-named branch of the base repository as the push target. The head and base repos are compared by
    their numeric ids when GitHub sends both; else by name, ignoring case, as GitHub does (`Acme/Widget` is the
    repo `acme/widget`)."""
    author = (pr.get("user") or {}).get("login", "")
    if author not in UPDATE_BOTS:
        return f"author {author} is not an update bot"
    if not _same_repo(repo, pr):
        return FORK
    return None


def _same_repo(repo: str, pr: dict[str, Any]) -> bool:
    head = (pr.get("head") or {}).get("repo") or {}
    base = (pr.get("base") or {}).get("repo") or {}
    head_id, base_id = head.get("id"), base.get("id")
    if isinstance(head_id, int) and isinstance(base_id, int):
        return head_id == base_id
    name = head.get("full_name")
    return isinstance(name, str) and name.lower() == repo.lower()


def canonical_repo(repo: str, pr: dict[str, Any]) -> str:
    """The repo's name as GitHub spells it (the pull's `base.repo.full_name`), else `repo` as given. Run ids use
    the spelling, and a webhook always carries GitHub's, so every path that makes a run uses it too. The
    one-run-per-PR index and the run lookups ignore case (migration 0004), so a repo renamed only in case still
    keeps one active run per PR."""
    name = ((pr.get("base") or {}).get("repo") or {}).get("full_name")
    return name if isinstance(name, str) and name.lower() == repo.lower() else repo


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
