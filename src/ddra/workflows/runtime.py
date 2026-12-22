"""Process-wide wiring the durable steps use: model provider, price table, database URL, budget limits.

Set once at process start (service or test). Steps read it; it is never part of recorded step output.
"""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from ddra.agent.pricing import PriceTable
from ddra.agent.provider import Provider
from ddra.core.config import AutoRule, PushPolicy
from ddra.core.images import NODE_IMAGE
from ddra.core.repo_settings import RepoPolicy
from ddra.core.update_bots import default_bots
from ddra.github.client import GitHubClient
from ddra.storage.spend_scope import Cap


def _no_github(repo: str) -> GitHubClient:
    raise RuntimeError(f"no GitHub client configured (asked for {repo})")


def _no_account(repo: str) -> int | None:
    return None  # tests and benchmarks: no App, so no account cap applies


def spend_caps(
    budget_usd_per_day: float | None, repo_policy: RepoPolicy | None, repo: str | None, account_id: int | None
) -> tuple[Cap, ...]:
    """The daily caps a call of a run must fit: all runs, its account, its repo. Runtime.spend_caps_for and
    `ddra-admin doctor` both build them here, so doctor reports the caps a run is held to."""
    caps: list[Cap] = []
    if budget_usd_per_day is not None:
        caps.append(Cap("all", budget_usd_per_day))
    if repo_policy is not None:
        if (usd := repo_policy.account_budget(account_id)) is not None:
            caps.append(Cap("account", usd, str(account_id)))
        if repo is not None and (usd := repo_policy.repo_budget(repo)) is not None:
            caps.append(Cap("repo", usd, repo.lower()))
    return tuple(caps)


@dataclass
class Runtime:
    provider: Provider
    prices: PriceTable
    database_url: str
    github: Callable[[str], GitHubClient] = _no_github  # repo -> client authenticated for that repo
    # repo -> the id of the GitHub account whose App installation holds it, from the same lookup as the token mint
    # (github/app_auth.py). An account's daily cap is keyed by it: a reinstall keeps it.
    account_of: Callable[[str], int | None] = _no_account
    work_dir: Path = Path(".cache/runs")
    trace_dir: Path | None = None  # one <run>.spans.jsonl per run; None: <work_dir>/traces
    image: str = NODE_IMAGE  # pinned by digest, like every image that runs repository code
    push_policy: PushPolicy = "approve_first"
    auto_rule: AutoRule = "off"  # Settings.auto_rule: off unless set (verification/auto_rule.py)
    bot_login: str | None = None
    app_id: int | None = None  # our App's id: its own check on a PR is never read as CI (github/own_checks.py)
    wait_poll_s: float = 900.0  # a lost webhook is picked up by the next poll
    # A green CI is read again after this long before it counts: checks that register late (a workflow chained by
    # workflow_run, an external status) get time to show up as pending.
    ci_settle_s: float = 120.0
    # Per-run limits (Settings.budget_usd_per_run / max_llm_calls / max_tool_calls). A round reads them through
    # a recorded step, so a restart with other settings does not change a run already in progress.
    budget_usd_per_run: float = 2.0
    budget_usd_per_day: float | None = None  # all runs together, last 24 hours; None: no such cap
    max_llm_calls: int = 25
    max_tool_calls: int = 60
    # Per-repository settings (core/repo_settings.py). None (tests, benchmarks): the service-wide push policy and
    # daily cap only. ddra-serve and ddra-live always set it.
    repo_policy: RepoPolicy | None = None
    # True while the sandbox engine is down (ddra-serve sets the drainer's check here). A superseded run then starts
    # no successor: the drainer's reaper makes it once the engine answers. ddra-live and tests: never down.
    engine_down: Callable[[], bool] = lambda: False

    def push_policy_for(self, repo: str | None) -> PushPolicy:
        """The run's push policy: a listed repo's own can only narrow the service-wide one."""
        if self.repo_policy is None or repo is None:
            return self.push_policy
        return self.repo_policy.push_policy(repo, self.push_policy)

    def spend_caps_for(self, repo: str | None, account_id: int | None = None) -> tuple[Cap, ...]:
        """The daily caps a call of this run must fit: all runs, its account (the id recorded for the run), its
        repo."""
        return spend_caps(self.budget_usd_per_day, self.repo_policy, repo, account_id)

    def approvers_for(self, repo: str) -> frozenset[int] | None:
        """The user ids that may approve for this repo; None: any writer; empty: nobody (the repo is not listed)."""
        return self.repo_policy.approvers(repo) if self.repo_policy is not None else None

    def update_bots_for(self, repo: str) -> frozenset[str]:
        """The update bots whose PRs this repo takes. No settings (tests, benchmarks): Dependabot and Renovate."""
        return self.repo_policy.update_bots(repo) if self.repo_policy is not None else default_bots(repo)

    def allows(self, repo: str) -> bool:
        """Whether a new run may start for this repo. No settings (tests, benchmarks): yes."""
        return self.repo_policy is None or self.repo_policy.allows(repo)


_current: Runtime | None = None


def configure(runtime: Runtime) -> None:
    global _current
    _current = runtime


def current() -> Runtime:
    if _current is None:
        raise RuntimeError("ddra.workflows.runtime.configure() was not called")
    return _current
