"""A fake GitHub for doctor's checks (the doctor Reader interface), and Facts built from it."""

from dataclasses import dataclass, field
from typing import Any

from ddra.admin.doctor.facts import Facts, read_github
from ddra.admin.doctor.github_read import Reader
from ddra.core.config import Settings
from ddra.core.repo_settings import RepoPolicy, SettingsFile
from ddra.github.errors import RequestRejectedError
from ddra.live.setup_app import EVENTS, PERMISSIONS
from ddra.storage.db import Conn

REPO = "Acme/Widget"  # GitHub's spelling
ACCOUNT_ID = 4242


def installation(**changes: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": 77,
        "account": {"login": "Acme", "id": ACCOUNT_ID},
        "permissions": dict(PERMISSIONS),
        "events": list(EVENTS),
        "suspended_at": None,
    }
    return base | changes


def pull(
    number: int, login: str = "dependabot[bot]", head_repo: str = REPO, created: str = "2026-12-19T10:00:00Z"
) -> dict[str, Any]:
    return {
        "number": number,
        "id": 1000 + number,
        "user": {"login": login, "type": "Bot" if login.endswith("[bot]") else "User"},
        "head": {"sha": f"sha{number}", "ref": f"bump-{number}", "repo": {"full_name": head_repo}},
        "created_at": created,
    }


@dataclass
class FakeGitHub:
    """Only GETs, by construction: `calls` records each read."""

    install: dict[str, Any] | None = field(default_factory=installation)
    repo: dict[str, Any] = field(default_factory=lambda: {"full_name": REPO, "default_branch": "main"})
    files: dict[str, bytes] = field(default_factory=lambda: {"package.json": b"{}", "package-lock.json": b"{}"})
    links: frozenset[str] = frozenset()  # paths that are symbolic links
    unreadable: frozenset[str] = frozenset()  # regular files GitHub gives no bytes for (over the size limit)
    truncated: bool = False
    pulls: list[dict[str, Any]] = field(default_factory=lambda: [pull(1)])
    users: dict[int, str] = field(default_factory=dict)  # id -> current login
    writers: frozenset[str] = frozenset()
    calls: list[str] = field(default_factory=list)

    def installation(self, repo: str) -> dict[str, Any] | None:
        self.calls.append(f"installation {repo}")
        return self.install

    def repository(self, repo: str) -> dict[str, Any]:
        self.calls.append(f"repository {repo}")
        if self.install is None:
            raise RequestRejectedError(f"GET /repos/{repo}: HTTP 404")
        return self.repo

    def tree(self, repo: str, ref: str) -> tuple[list[dict[str, Any]], bool]:
        self.calls.append(f"tree {repo} {ref}")
        entries = [
            {"path": p, "type": "blob", "mode": "120000" if p in self.links else "100644"} for p in sorted(self.files)
        ]
        return entries, self.truncated

    def file(self, repo: str, path: str, ref: str) -> bytes | None:
        self.calls.append(f"file {path}")
        return None if path in self.links | self.unreadable else self.files.get(path)

    def open_pulls(self, repo: str) -> list[dict[str, Any]]:
        self.calls.append(f"pulls {repo}")
        return self.pulls

    def user(self, repo: str, user_id: int) -> dict[str, Any] | None:
        login = self.users.get(user_id)
        return None if login is None else {"login": login, "id": user_id}

    def can_write(self, repo: str, login: str) -> bool:
        return login in self.writers


def settings(**values: Any) -> Settings:
    base: dict[str, Any] = {"budget_usd_per_day": 10.0, "repos": REPO}
    return Settings(_env_file=None, **(base | values))  # type: ignore[call-arg]


def policy_file(repos: dict[str, Any], accounts: dict[str, Any] | None = None) -> RepoPolicy:
    parsed = SettingsFile.model_validate({"version": 1, "repos": repos, "accounts": accounts or {}})
    return RepoPolicy.from_file(parsed, source="/etc/ddra/repos.toml")


def facts(
    gh: Reader | None = None,
    *,
    repo: str = REPO,
    cfg: Settings | None = None,
    policy: RepoPolicy | str | None = "default",
    db: Conn | None = None,
) -> Facts:
    gh = gh or FakeGitHub()
    cfg = cfg or settings()
    if policy == "default":
        loaded: RepoPolicy | None = RepoPolicy.from_repo_list(cfg.repo_list, cfg.push_policy)
        error = ""
    elif isinstance(policy, str):
        loaded, error = None, policy
    else:
        loaded, error = policy, ""
    inst, inst_err, repository, repo_err = read_github(gh, repo)
    return Facts(
        repo=repo,
        settings=cfg,
        policy=loaded,
        policy_error=error,
        reader=gh,
        installation=inst,
        install_error=inst_err,
        repository=repository,
        repo_error=repo_err,
        db=db,
        db_error="" if db is not None else "no database in this test",
    )
