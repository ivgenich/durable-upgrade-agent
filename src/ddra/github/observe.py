"""Read-only digests the waiting workflow polls: CI result, review state, risky base-branch workflows."""

import base64
import re
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any, Literal, TypedDict

from ddra.github.client import GitHubClient
from ddra.github.errors import RequestRejectedError, UnclearResponseError
from ddra.github.own_checks import is_own
from ddra.github.permissions import can_write

PER_PAGE = 100
MAX_PAGES = 50
FAILING_CONCLUSIONS = {"failure", "timed_out", "cancelled", "action_required", "startup_failure", "stale"}
RISKY_TRIGGERS = ("pull_request_target", "workflow_run")
_TRIGGER_RE = re.compile(rf"(?<![\w-])({'|'.join(RISKY_TRIGGERS)})(?![\w-])")

CIState = Literal["pending", "success", "failure", "none"]
ReviewState = Literal["approved", "changes_requested", "none"]


class CIStatus(TypedDict):
    state: CIState
    failing: list[str]


class ListCutError(Exception):
    """The list goes on past MAX_PAGES full pages, so its end was not read."""


def list_all(
    gh: GitHubClient, path: str, key: str | None = None, *, cut: bool = False, **params: Any
) -> Iterator[dict[str, Any]]:
    """Every item of a paginated list endpoint, up to MAX_PAGES pages; `key` names the array when the page is an
    object. `cut`: raise ListCutError after the last page read when it was full, for a caller that must not decide
    on a part of the list. Without it the list just ends there."""
    for page in range(1, MAX_PAGES + 1):
        body = gh.get(path, per_page=PER_PAGE, page=page, **params)
        items = (body.get(key) if isinstance(body, dict) else None) if key else body
        if not isinstance(items, list):  # a 200 of the wrong shape: unclear, retried like one that is not JSON
            raise UnclearResponseError(f"GET {path}: the answer is not a list")
        yield from items
        if len(items) < PER_PAGE:
            return
    if cut:
        raise ListCutError(f"at least {MAX_PAGES * PER_PAGE}, more than are read")


def ci_status(gh: GitHubClient, repo: str, sha: str, own_app: int | None = None) -> CIStatus:
    """Check runs (latest per name, GitHub's default filter) plus commit statuses (latest per context).

    `own_app`: our App's id. The service's own status check (github/own_checks.py) is not CI: open, it would hold the
    run waiting for itself; ended, it would turn "no checks" into "all green". Any other check of that App is CI.
    """
    failing: list[str] = []
    pending = seen = False
    for run in list_all(gh, f"/repos/{repo}/commits/{sha}/check-runs", key="check_runs"):
        if is_own(run, own_app):
            continue
        seen = True
        if run.get("status") != "completed":
            pending = True
        elif run.get("conclusion") in FAILING_CONCLUSIONS:
            failing.append(str(run.get("name")))
    # The combined status lists its contexts in pages too: a failing one past the first 100 must still count.
    for status in list_all(gh, f"/repos/{repo}/commits/{sha}/status", key="statuses"):
        seen = True
        if status.get("state") in ("failure", "error"):
            failing.append(str(status.get("context")))
        elif status.get("state") == "pending":
            pending = True
    state: CIState = "failure" if failing else "pending" if pending else "success" if seen else "none"
    return {"state": state, "failing": sorted(failing)}


def review_state(
    gh: GitHubClient,
    repo: str,
    pr: int,
    head_sha: str,
    *,
    since: str | None = None,
    approvers: frozenset[int] | None = None,
) -> ReviewState:
    """Latest deciding review per user, counting only reviews of `head_sha`; a COMMENTED review changes nothing.

    An approval counts only from a user with write access: anyone can leave an APPROVED review on a public repo. A
    bot's approval never counts, even with write access (another App installed on the repo); a bot's request for
    changes still stops the run. With `approvers` (user ids from the repo's list), only a listed writer's approval
    counts.
    With `since` (a GitHub time), a review counts only if GitHub dated it later: a review left for an earlier run's
    commit can carry the same commit id as ours (live 2026-12-16, ddra-scratch#2). A review with no readable date
    does not count then.
    """
    after = parse_time(since) if since is not None else None
    if since is not None and after is None:
        return "none"  # no readable start: nothing can be shown to be newer
    latest: dict[str, str] = {}
    for review in list_all(gh, f"/repos/{repo}/pulls/{pr}/reviews"):
        if review.get("commit_id") != head_sha:
            continue
        if after is not None and not ((at := parse_time(review.get("submitted_at"))) and at > after):
            continue
        state = str(review.get("state", "")).upper()
        author = review.get("user") or {}
        login = str(author.get("login", ""))
        if state == "APPROVED" and (author.get("type") == "Bot" or login.endswith("[bot]")):
            continue  # a bot cannot approve, as for the approval comment (approval/decision.py); it may still block
        if state == "APPROVED" and approvers is not None and author.get("id") not in approvers:
            continue  # the repo's approver list narrows who may approve (core/repo_settings.py)
        if state in ("APPROVED", "CHANGES_REQUESTED"):
            latest[login] = state
        elif state == "DISMISSED":
            latest.pop(login, None)
    if "CHANGES_REQUESTED" in latest.values():
        return "changes_requested"
    approving = (login for login, state in latest.items() if state == "APPROVED")
    return "approved" if any(can_write(gh, repo, login) for login in approving) else "none"


def parse_time(value: object) -> datetime | None:
    """A GitHub ISO-8601 time, or None when it is missing or not a time."""
    if not isinstance(value, str) or not value:
        return None
    try:
        at = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return at if at.tzinfo is not None else at.replace(tzinfo=UTC)


def _triggers(text: str) -> list[str]:
    code = "\n".join(line.split("#", 1)[0] for line in text.splitlines())
    return sorted(set(_TRIGGER_RE.findall(code)))


def workflow_risk(gh: GitHubClient, repo: str, base_ref: str) -> list[str]:
    """Advisory only: base-branch workflows whose triggers run with secrets outside our push ("path: trigger")."""
    try:
        entries = gh.get(f"/repos/{repo}/contents/.github/workflows", ref=base_ref)
    except RequestRejectedError:
        return []  # no workflows directory on the base branch
    findings: list[str] = []
    for entry in sorted(entries, key=lambda e: str(e.get("path"))):
        path = str(entry.get("path", ""))
        if entry.get("type") != "file" or not path.endswith((".yml", ".yaml")):
            continue
        blob = gh.get(f"/repos/{repo}/contents/{path}", ref=base_ref)
        text = base64.b64decode(blob.get("content", "")).decode("utf-8", errors="replace")
        findings.extend(f"{path}: {trigger}" for trigger in _triggers(text))
    return findings
