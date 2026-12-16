"""Discovery's rules, as pure functions over parsed GitHub data. Each screen returns why a PR is left out, or "".

A shadow case is an open Dependabot PR, opened in the window, in a public JavaScript or TypeScript repository with
an allowed licence, that only the bot has pushed to (so no human fix yet), bumping one named package, whose head
checks failed. Every rule reads only what GitHub shows before any repair, so the case set cannot depend on results.
"""

import hashlib
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from ddra.bench.real.mined import versions
from ddra.bench.real.mined.pr import Commit
from ddra.bench.real.mined.screen import ALLOWED_LICENSES, FAILED, LANGUAGES, SHA256

BOT = "dependabot"  # the PR author, as GraphQL names it
BOT_COMMITTER = "dependabot[bot]"  # the commit author login
MAX_BOT_COMMITS = 5
SEARCH_LANGUAGES = ("JavaScript", "TypeScript")


@dataclass(frozen=True, slots=True)
class OpenPr:
    repo: str
    number: int
    title: str
    url: str
    created_at: str
    state: str  # OPEN | CLOSED | MERGED
    is_draft: bool
    author: str
    license: str
    is_fork: bool
    is_archived: bool
    language: str
    base_ref: str
    total_commits: int
    commits: tuple[Commit, ...]

    @property
    def key(self) -> str:
        return f"{self.repo}#{self.number}"


def _str(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _commit(node: dict[str, Any]) -> Commit:
    c = node.get("commit") or {}
    user = ((c.get("author") or {}).get("user") or {}).get("login")
    parents = tuple(_str(p.get("oid")) for p in ((c.get("parents") or {}).get("nodes") or []))
    return Commit(_str(c.get("oid")), _str(user), parents, _str((c.get("statusCheckRollup") or {}).get("state")))


def parse(node: dict[str, Any]) -> OpenPr | None:
    """None for a search hit that is not a pull request (or lacks the fields). Untrusted data: parsed only."""
    repo = node.get("repository") or {}
    if not node.get("number") or not repo.get("nameWithOwner"):
        return None
    commits = node.get("commits") or {}
    return OpenPr(
        repo=_str(repo["nameWithOwner"]),
        number=int(node["number"]),
        title=_str(node.get("title")),
        url=_str(node.get("url")),
        created_at=_str(node.get("createdAt")),
        state=_str(node.get("state")),
        is_draft=bool(node.get("isDraft")),
        author=_str((node.get("author") or {}).get("login")),
        license=_str((repo.get("licenseInfo") or {}).get("spdxId")),
        is_fork=bool(repo.get("isFork")),
        is_archived=bool(repo.get("isArchived")),
        language=_str((repo.get("primaryLanguage") or {}).get("name")),
        base_ref=_str(node.get("baseRefName")),
        total_commits=int(commits.get("totalCount") or 0),
        commits=tuple(_commit(n) for n in commits.get("nodes") or []),
    )


def first_screen(pr: OpenPr) -> str:
    """Why `pr` is left out on its search data alone ("" if it is not)."""
    if pr.author != BOT:
        return f"author {pr.author!r} is not Dependabot"
    if pr.state != "OPEN" or pr.is_draft:
        return "not open, or a draft"
    if pr.license not in ALLOWED_LICENSES:
        return f"licence {pr.license or 'none'} not allowed"
    if pr.is_fork or pr.is_archived:
        return "fork or archived repository"
    if pr.language not in LANGUAGES:
        return f"primary language {pr.language or 'none'}"
    if not 1 <= pr.total_commits <= MAX_BOT_COMMITS or len(pr.commits) != pr.total_commits:
        return f"{pr.total_commits} commits"
    if any(c.author != BOT_COMMITTER for c in pr.commits):
        return "a commit not by Dependabot (someone already pushed)"
    if any(len(c.parents) != 1 for c in pr.commits):
        return "a merge commit in the PR"
    if any(SHA256.fullmatch(c.sha) for c in pr.commits):
        return "commit ids are not SHA-1"
    if versions.parse(pr.title, "") is None:
        return "title names no single package (a grouped update)"
    return ""


def head_screen(state: str) -> str:
    """The head commit's combined check state must be failed (search's status:failure can be out of date)."""
    return "" if state in FAILED else f"head checks {state or 'none'}, not failed"


def failing_checks(check_runs: Any) -> list[str]:
    """Names of the failed check runs on a commit (the REST check-runs answer), sorted, without repeats."""
    runs = check_runs.get("check_runs") if isinstance(check_runs, dict) else None
    if not isinstance(runs, list):
        return []
    bad = {"failure", "timed_out", "startup_failure", "cancelled", "action_required"}
    return sorted({str(r.get("name", ""))[:120] for r in runs if isinstance(r, dict) and r.get("conclusion") in bad})


def windows(now: datetime, hours: int, slice_hours: int) -> list[tuple[str, str]]:
    """The last `hours` before `now`, in slices of `slice_hours` (GitHub search returns at most 1,000 hits each),
    oldest first, as ISO times to the second."""
    if hours <= 0 or slice_hours <= 0:
        raise ValueError("hours and slice_hours must be positive")
    end = now.replace(microsecond=0)
    start = end - timedelta(hours=hours)
    out = []
    while start < end:
        stop = min(start + timedelta(hours=slice_hours), end)
        out.append((start.strftime("%Y-%m-%dT%H:%M:%SZ"), stop.strftime("%Y-%m-%dT%H:%M:%SZ")))
        start = stop
    return out


def search_query(language: str, start: str, end: str) -> str:
    return (
        f"is:pr is:open archived:false author:app/dependabot status:failure language:{language} created:{start}..{end}"
    )


def screen_order(keys: list[str]) -> list[str]:
    """The order PRs get the per-PR screen in: by SHA-256 of owner/repo#pr. Fixed before any result is known, so a
    cap on how many are screened takes an arbitrary, not a chosen, subset."""
    return sorted(keys, key=lambda k: hashlib.sha256(k.encode()).hexdigest())
