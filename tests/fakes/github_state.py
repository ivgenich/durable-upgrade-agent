"""In-memory repositories: branches, commits, pull requests, comments and reviews."""

import hashlib
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from tests.fakes.ci_state import CheckRun, CommitStatus

_EPOCH = datetime(2026, 12, 13, 12, 0, 0, tzinfo=UTC)


@dataclass
class Commit:
    oid: str
    parents: list[str]
    message: str
    files: dict[str, str]  # path -> full text content at this commit
    author: str
    date: str
    committer: str = "web-flow"  # API and web-UI commits; a pushed commit has its pusher's login here
    verified: bool = True  # GitHub-signed; a pushed commit is unverified unless its pusher signed it


@dataclass
class PullRequest:
    number: int
    head_ref: str
    base_ref: str
    head_sha: str
    author: str = "dependabot[bot]"
    title: str = "Bump js-yaml from 3.14.1 to 4.1.0"
    auto_merge: bool = False  # GitHub auto-merge armed by a maintainer
    state: str = "open"  # open | closed
    id: int = 0  # GitHub's global PR id; 0 means "derive from the number" (rest_shapes.pull)
    created_at: str = ""  # set by FakeGitHub.seed_pr
    merge_conflict: bool = False  # the head conflicts with the base: REST shows mergeable false, state "dirty"
    # GitHub computes `mergeable` lazily: after the head moves, the next PR read shows null ("unknown"), then the value.
    mergeable_stale: bool = False
    conflict_on_next_push: bool = False  # the next push to the head makes the PR conflict (e.g. the base moved too)


@dataclass
class IssueComment:
    id: int
    body: str
    user: str
    created_at: str
    updated_at: str = ""  # set when the comment is edited; GitHub keeps created_at


@dataclass
class Review:
    id: int
    state: str  # APPROVED | CHANGES_REQUESTED | COMMENTED
    body: str
    user: str
    commit_id: str
    submitted_at: str


@dataclass
class Repo:
    owner: str
    name: str
    branches: dict[str, str] = field(default_factory=dict)
    commits: dict[str, Commit] = field(default_factory=dict)
    pulls: dict[int, PullRequest] = field(default_factory=dict)
    comments: dict[int, list[IssueComment]] = field(default_factory=dict)
    reviews: dict[int, list[Review]] = field(default_factory=dict)
    roles: dict[str, str] = field(default_factory=dict)  # login -> role_name; absent means "none"
    check_runs: dict[str, list[CheckRun]] = field(default_factory=dict)  # commit sha -> runs
    statuses: dict[str, list[CommitStatus]] = field(default_factory=dict)  # commit sha -> statuses
    # Like a GitHub Actions workflow on push: a check run of this name is queued for every new commit. None: no CI.
    ci_on_push: str | None = "ci"
    activity: list[dict[str, Any]] = field(default_factory=list)  # GET /repos/{repo}/activity, oldest first

    @property
    def full_name(self) -> str:
        return f"{self.owner}/{self.name}"

    def resolve(self, ref: str) -> Commit | None:
        """A branch name or a full commit SHA."""
        oid = self.branches.get(ref, ref)
        return self.commits.get(oid)

    def history(self, start: str) -> list[Commit]:
        """First-parent walk from `start`, newest first (enough for linear PR branches)."""
        out: list[Commit] = []
        commit = self.resolve(start)
        while commit is not None:
            out.append(commit)
            commit = self.commits.get(commit.parents[0]) if commit.parents else None
        return out

    def move_branch(self, branch: str, oid: str) -> None:
        before = self.branches.get(branch)
        if before is None:
            kind = "branch_creation"
        else:
            kind = "push" if before in {c.oid for c in self.history(oid)} else "force_push"
        self.activity.append(
            {
                "id": len(self.activity) + 1,
                "ref": f"refs/heads/{branch}",
                "before": before,
                "after": oid,
                "activity_type": kind,
            }
        )
        self.branches[branch] = oid
        for pr in self.pulls.values():
            if pr.head_ref == branch:
                pr.head_sha = oid


class GitHubState:
    """All repos plus the deterministic sources for oids, ids and timestamps."""

    def __init__(self) -> None:
        self.repos: dict[str, Repo] = {}
        self.checks_permission = "write"  # the installation's Checks permission: "read" refuses every check write
        self._counter = 0
        self._skipped = 0.0  # seconds added by advance(): time that passed with nobody acting (a service outage)
        # Per instance: two test processes (pytest -n, or two checkouts testing at once) never share an oid, so the
        # Docker resources named after a head sha never collide between them.
        self._seed = uuid.uuid4().hex

    def tick(self) -> int:
        self._counter += 1
        return self._counter

    def now(self) -> str:
        return (_EPOCH + timedelta(seconds=self._skipped + self.tick())).strftime("%Y-%m-%dT%H:%M:%SZ")

    def advance(self, seconds: float) -> None:
        """Move the clock forward: later timestamps are `seconds` later (a deadline that passed meanwhile)."""
        self._skipped += seconds

    def new_oid(self, *parts: str) -> str:
        # Unpredictable to callers in the same way real SHAs are: the counter makes identical content differ.
        digest = hashlib.sha1(usedforsecurity=False)
        for part in (self._seed, *parts, str(self.tick())):
            digest.update(part.encode())
        return digest.hexdigest()

    def repo(self, full_name: str) -> Repo | None:
        """Like GitHub, a name in another case finds the same repo."""
        found = self.repos.get(full_name)
        if found is None:
            found = next((r for name, r in self.repos.items() if name.lower() == full_name.lower()), None)
        return found

    def add_repo(self, full_name: str) -> Repo:
        owner, name = full_name.split("/", 1)
        return self.repos.setdefault(full_name, Repo(owner=owner, name=name))

    def create_commit(
        self,
        repo: Repo,
        *,
        branch: str,
        message: str,
        author: str,
        additions: dict[str, str] | None = None,
        deletions: list[str] | None = None,
        committer: str = "web-flow",
        verified: bool = True,
    ) -> Commit:
        """Commit on top of the branch tip (or as a root commit) and move the branch."""
        parent = repo.branches.get(branch)
        files = dict(repo.commits[parent].files) if parent else {}
        for path in deletions or []:
            files.pop(path, None)
        files.update(additions or {})
        snapshot = "\0".join(f"{p}={c}" for p, c in sorted(files.items()))
        commit = Commit(
            oid=self.new_oid(parent or "", message, snapshot),
            parents=[parent] if parent else [],
            message=message,
            files=files,
            author=author,
            date=self.now(),
            committer=committer,
            verified=verified,
        )
        repo.commits[commit.oid] = commit
        prs = [pr for pr in repo.pulls.values() if pr.head_ref == branch]
        for pr in prs:
            pr.merge_conflict = pr.merge_conflict or pr.conflict_on_next_push
            pr.conflict_on_next_push = False
            pr.mergeable_stale = True
        # ci_on_push models pull_request CI, which GitHub does not run on a PR with merge conflicts.
        if repo.ci_on_push and not any(pr.merge_conflict for pr in prs):
            repo.check_runs.setdefault(commit.oid, []).append(CheckRun(self.tick(), repo.ci_on_push, "queued", None))
        repo.move_branch(branch, commit.oid)
        return commit
