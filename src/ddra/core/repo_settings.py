"""Per-repository settings: which repositories the service works on, their push policy, approvers and daily budgets.

The settings file (DDRA_REPO_SETTINGS, core/repo_settings_file.py) is validated by these models: unknown keys,
wrong types and malformed names are refused, so a typo stops the service at start instead of loosening a limit.

A repository that is not listed is ignored: no run starts for it, in webhook mode or in poll mode. A listed
repository's push policy can only narrow the service-wide one: `auto` holds only when DDRA_PUSH_POLICY is `auto`
too. Budgets add caps; they never raise DDRA_BUDGET_USD_PER_DAY, which still applies to all runs together.
`approvers`, when set, narrows who may approve: a listed login that also has write access. Unset, any writer may.

An installation is named by its GitHub installation id (the number in its settings URL). A run's installation is
recorded when its repair begins, from the token mint, so its spend stays in that installation's scope.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from ddra.core.config import PushPolicy

_ACCOUNT = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})")
_REPO = re.compile(rf"{_ACCOUNT.pattern}/[A-Za-z0-9._-]{{1,100}}")
_INSTALLATION = re.compile(r"[1-9][0-9]{0,18}")
_STRICT = ConfigDict(extra="forbid", strict=True, frozen=True)


class RepoEntry(BaseModel):
    model_config = _STRICT
    push_policy: PushPolicy = "approve_first"
    daily_budget_usd: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    approvers: list[str] | None = Field(default=None, min_length=1)

    @field_validator("approvers")
    @classmethod
    def _logins(cls, value: list[str] | None) -> list[str] | None:
        for login in value or ():
            if login.endswith("[bot]"):
                raise ValueError(f"{login!r} is a bot: bots cannot approve")
            if not _ACCOUNT.fullmatch(login):
                raise ValueError(f"approvers must be GitHub logins, not {login!r}")
        _no_case_twins(value or (), "approver")
        return value


class InstallationEntry(BaseModel):
    model_config = _STRICT
    account: str | None = None  # for the reader only: the account the installation belongs to
    daily_budget_usd: float | None = Field(default=None, gt=0, allow_inf_nan=False)


class SettingsFile(BaseModel):
    """The whole file. `version` is required, so a later layout can be told apart."""

    model_config = _STRICT
    version: Literal[1]
    installations: dict[str, InstallationEntry] = Field(default_factory=dict)
    repos: dict[str, RepoEntry] = Field(min_length=1)

    @field_validator("repos")
    @classmethod
    def _repo_names(cls, value: dict[str, RepoEntry]) -> dict[str, RepoEntry]:
        for name in value:
            if not _REPO.fullmatch(name):
                raise ValueError(f"repository names must be owner/name, not {name!r}")
        _no_case_twins(value, "repository")
        return value

    @field_validator("installations")
    @classmethod
    def _installation_ids(cls, value: dict[str, InstallationEntry]) -> dict[str, InstallationEntry]:
        for key in value:
            if not _INSTALLATION.fullmatch(key):
                raise ValueError(f"installations are named by their numeric id, not {key!r}")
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
    installations: dict[str, InstallationEntry] = field(default_factory=dict)
    source: str = "DDRA_REPOS"
    names: tuple[str, ...] = ()  # the listed repositories as written, in file order: what the poller lists

    @classmethod
    def from_file(cls, parsed: SettingsFile, source: str) -> RepoPolicy:
        return cls(
            repos={k.lower(): v for k, v in parsed.repos.items()},
            installations=dict(parsed.installations),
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

    def installation_budget(self, installation_id: int | None) -> float | None:
        entry = self.installations.get(str(installation_id)) if installation_id is not None else None
        return entry.daily_budget_usd if entry else None

    def approvers(self, repo: str) -> frozenset[str] | None:
        """The logins (lower case) that may approve for this repo, or None: any writer."""
        entry = self.repos.get(repo.lower())
        if entry is None or entry.approvers is None:
            return None
        return frozenset(login.lower() for login in entry.approvers)
