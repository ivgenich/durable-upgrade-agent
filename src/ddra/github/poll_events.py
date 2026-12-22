"""Synthetic webhook events from what the poller lists. Pure functions: GitHub JSON in, inbox rows out.

Each event has the shape of the webhook GitHub would have sent (only the fields event_router and inbox_processor
read), so the router and the dedup work unchanged. The delivery id is deterministic, `poll:<kind>:<id>:<version>`:
polling the same state again gives the same ids, which the inbox stores once.

- An open bump PR is a `pull_request` "opened" per head sha. A new head is a new id, and the processor treats it
  like a push (it supersedes the active run). The same head again is the same id.
- A comment is an `issue_comment` per (comment id, updated_at); a review a `pull_request_review` per review id.
- A completed check suite on one of our commits is a `check_suite` per (suite id, updated_at).
- Armed auto-merge and a closed PR are `pull_request` "auto_merge_enabled" and "closed", which wake the run.
- A bot PR opened before the poller's cut-off (app/poller.py) gives no event unless it already has a run.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from ddra.github.event_router import author_refusal


@dataclass(frozen=True)
class PollEvent:
    delivery_id: str
    event: str
    payload: dict[str, Any]


def _repository(repo: str) -> dict[str, Any]:
    return {"full_name": repo}


def _pull_request(repo: str, pr: dict[str, Any], action: str, version: str) -> PollEvent:
    payload = {"action": action, "number": pr["number"], "pull_request": pr, "repository": _repository(repo)}
    return PollEvent(f"poll:{action}:{pr['id']}:{version}", "pull_request", payload)


def _created(pr: dict[str, Any]) -> datetime | None:
    raw = pr.get("created_at")
    try:
        return datetime.fromisoformat(str(raw).replace("Z", "+00:00")) if raw else None
    except ValueError:
        return None


def from_open_pulls(
    repo: str,
    pulls: list[dict[str, Any]],
    *,
    bots: frozenset[str],
    not_before: datetime | None = None,
    watched: frozenset[int] = frozenset(),
) -> list[PollEvent]:
    """Events for the open PRs an update bot opened: one per head, plus one when auto-merge is armed.
    `bots`: the repo's update bots; the author rule is the router's own (event_router.author_refusal).

    A PR opened before `not_before` gives no event unless it has already had a run, active or ended (`watched`):
    turning poll mode on must not start a paid run on every old bump PR in the repo. A PR with no creation time
    counts as old."""
    out: list[PollEvent] = []
    for pr in pulls:
        if author_refusal(pr, bots) is not None:
            continue
        created = _created(pr)
        too_old = not_before is not None and (created is None or created < not_before)
        if too_old and int(pr["number"]) not in watched:
            continue
        head = str(pr["head"]["sha"])
        out.append(_pull_request(repo, pr, "opened", head))
        if pr.get("auto_merge"):
            out.append(_pull_request(repo, pr, "auto_merge_enabled", head))
    return out


def from_closed_pull(repo: str, pr: dict[str, Any]) -> list[PollEvent]:
    """A PR with an active run that is no longer open: the run is woken and sees it closed."""
    if pr.get("state") != "closed":
        return []
    return [_pull_request(repo, pr, "closed", str(pr.get("closed_at") or pr["head"]["sha"]))]


def from_comments(repo: str, number: int, comments: list[dict[str, Any]]) -> list[PollEvent]:
    issue = {"number": number, "pull_request": {"url": f"/repos/{repo}/pulls/{number}"}}
    return [
        PollEvent(
            f"poll:issue_comment:{c['id']}:{c.get('updated_at') or c.get('created_at')}",
            "issue_comment",
            {"action": "created", "issue": issue, "comment": c, "repository": _repository(repo)},
        )
        for c in comments
    ]


def from_reviews(repo: str, number: int, reviews: list[dict[str, Any]]) -> list[PollEvent]:
    return [
        PollEvent(
            f"poll:pull_request_review:{r['id']}:{r.get('submitted_at')}",
            "pull_request_review",
            {"action": "submitted", "review": r, "pull_request": {"number": number}, "repository": _repository(repo)},
        )
        for r in reviews
    ]


def from_check_suites(repo: str, suites: list[dict[str, Any]]) -> list[PollEvent]:
    """Only completed suites: a run waiting for CI acts on a result, not on a queued suite."""
    return [
        PollEvent(
            f"poll:check_suite:{s['id']}:{s.get('updated_at') or s.get('conclusion')}",
            "check_suite",
            {"action": "completed", "check_suite": s, "repository": _repository(repo)},
        )
        for s in suites
        if s.get("status") == "completed"
    ]
