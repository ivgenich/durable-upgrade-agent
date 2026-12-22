"""Per-repository settings: which repositories the service works on, their push policy, approvers and daily budgets,
and a daily budget per GitHub account.

The settings file (DDRA_REPO_SETTINGS, core/repo_settings_file.py) is validated by these models: unknown keys,
wrong types and malformed names are refused, so a typo stops the service at start instead of loosening a limit.

A repository that is not listed is ignored: no run starts for it, in webhook mode or in poll mode. A listed
repository's push policy can only narrow the service-wide one: `auto` holds only when DDRA_PUSH_POLICY is `auto`
too. Budgets add caps; they never raise DDRA_BUDGET_USD_PER_DAY, which still applies to all runs together.
`approvers`, when set, narrows who may approve: a listed GitHub user (matched by numeric user id, so a login that
changes hands does not pass) that also has write access. Unset, any writer may. A repo no longer listed has no
approvers at all: its runs still in progress can be rejected or end, never approved.
`extra_update_bots` adds bot logins to Dependabot and Renovate for that repo (core/update_bots.py).

An account is the GitHub user or organization that installed the App, named by its numeric id (`gh api
users/<login> --jq .id`; it works for an organization too). A run's account is recorded when its repair begins,
from the same lookup that mints its token, so its spend stays in that account's scope. The id, not the login and
not the installation id: a renamed account keeps its id, and so does an uninstall and reinstall of the App, so
neither starts a fresh cap.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from ddra.core.config import PushPolicy
from ddra.core.update_bots import DEFAULT_UPDATE_BOTS, check_entries

_ACCOUNT = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})")
_REPO = re.compile(rf"{_ACCOUNT.pattern}/[A-Za-z0-9._-]{{1,100}}")
_ACCOUNT_ID = re.compile(r"[1-9][0-9]{0,18}")
_STRICT = ConfigDict(extra="forbid", strict=True, frozen=True)


class Approver(BaseModel):
    """A GitHub user, by numeric id (`gh api users/<login> --jq .id`). The login is for the reader and the logs."""

    model_config = _STRICT
    login: str
    id: int = Field(gt=0)

    @field_validator("login")
    @classmethod
    def _login(cls, login: str) -> str:
        if login.endswith("[bot]"):
            raise ValueError(f"{login!r} is a bot: bots cannot approve")
        if not _ACCOUNT.fullmatch(login):
            raise ValueError(f"approvers must be GitHub logins, not {login!r}")
        return login


class RepoEntry(BaseModel):
    model_config = _STRICT
    push_policy: PushPolicy = "approve_first"
    daily_budget_usd: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    approvers: list[Approver] | None = Field(default=None, min_length=1)
    extra_update_bots: list[str] | None = Field(default=None, min_length=1)

    @field_validator("approvers")
    @classmethod
    def _unique(cls, value: list[Approver] | None) -> list[Approver] | None:
        _no_case_twins((a.login for a in value or ()), "approver")
        ids = [a.id for a in value or ()]
        if len(set(ids)) != len(ids):
            raise ValueError("an approver id is listed twice")
        return value

    @field_validator("extra_update_bots")
    @classmethod
    def _bot_logins(cls, value: list[str] | None) -> list[str] | None:
        check_entries(value or ())
        return value


class AccountEntry(BaseModel):
    model_config = _STRICT
    login: str | None = None  # for the reader only: the account's login when the file was written
    daily_budget_usd: float | None = Field(default=None, gt=0, allow_inf_nan=False)


class SettingsFile(BaseModel):
    """The whole file. `version` is required, so a later layout can be told apart."""

    model_config = _STRICT
    version: Literal[1]
    accounts: dict[str, AccountEntry] = Field(default_factory=dict)
    repos: dict[str, RepoEntry] = Field(min_length=1)

    @field_validator("repos")
    @classmethod
    def _repo_names(cls, value: dict[str, RepoEntry]) -> dict[str, RepoEntry]:
        for name in value:
            if not _REPO.fullmatch(name):
                raise ValueError(f"repository names must be owner/name, not {name!r}")
        _no_case_twins(value, "repository")
        return value

    @field_validator("accounts")
    @classmethod
    def _account_ids(cls, value: dict[str, AccountEntry]) -> dict[str, AccountEntry]:
        for key in value:
            if not _ACCOUNT_ID.fullmatch(key):
                raise ValueError(f"accounts are named by their numeric id, not {key!r}")
        return value


def _no_case_twins(names: Iterable[str], what: str) -> None:
    seen: set[str] = set()
    for name in names:
        if name.lower() in seen:
            raise ValueError(f"{what} {name!r} is listed twice (GitHub names ignore case)")
        seen.add(name.lower())


@dataclass(frozen=True)
class RepoPolicy:
    """The settings the service runs with, repos keyed by lower-case name. `source` says where they came from."""

    repos: dict[str, RepoEntry]
    accounts: dict[str, AccountEntry] = field(default_factory=dict)
    source: str = "DDRA_REPOS"
    names: tuple[str, ...] = ()  # the listed repositories as written, in file order: what the poller lists

    @classmethod
    def from_file(cls, parsed: SettingsFile, source: str) -> RepoPolicy:
        return cls(
            repos={k.lower(): v for k, v in parsed.repos.items()},
            accounts=dict(parsed.accounts),
            source=source,
            names=tuple(parsed.repos),
        )

    @classmethod
    def from_repo_list(cls, names: tuple[str, ...], push_policy: PushPolicy) -> RepoPolicy:
        """No settings file: DDRA_REPOS is the allowlist, and each repo keeps the service-wide push policy."""
        entry = RepoEntry(push_policy=push_policy)
        return cls(repos={n.lower(): entry for n in names}, names=names)

    def allows(self, repo: str) -> bool:
        return repo.lower() in self.repos

    def push_policy(self, repo: str, service_policy: PushPolicy) -> PushPolicy:
        """`auto` only when both the service and this repo say so; an unlisted repo is `approve_first`."""
        entry = self.repos.get(repo.lower())
        if entry is None or service_policy != "auto":
            return "approve_first"
        return entry.push_policy

    def repo_budget(self, repo: str) -> float | None:
        entry = self.repos.get(repo.lower())
        return entry.daily_budget_usd if entry else None

    def account_budget(self, account_id: int | None) -> float | None:
        entry = self.accounts.get(str(account_id)) if account_id is not None else None
        return entry.daily_budget_usd if entry else None

    def update_bots(self, repo: str) -> frozenset[str]:
        """The logins, in lower case, of the bots whose PRs this repo takes: Dependabot, Renovate and its own list."""
        entry = self.repos.get(repo.lower())
        extra = entry.extra_update_bots if entry else None
        return DEFAULT_UPDATE_BOTS | {login.lower() for login in extra or ()}

    def approvers(self, repo: str) -> frozenset[int] | None:
        """The user ids that may approve for this repo; None: any writer. A repo not listed gets the empty set:
        nobody may approve (a run of a repo taken off the list can only be rejected or end)."""
        entry = self.repos.get(repo.lower())
        if entry is None:
            return frozenset()
        if entry.approvers is None:
            return None
        return frozenset(a.id for a in entry.approvers)
