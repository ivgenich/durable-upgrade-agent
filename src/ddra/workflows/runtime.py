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
from ddra.github.client import GitHubClient


def _no_github(repo: str) -> GitHubClient:
    raise RuntimeError(f"no GitHub client configured (asked for {repo})")


@dataclass
class Runtime:
    provider: Provider
    prices: PriceTable
    database_url: str
    github: Callable[[str], GitHubClient] = _no_github  # repo -> client authenticated for that repo
    work_dir: Path = Path(".cache/runs")
    trace_dir: Path | None = None  # one <run>.spans.jsonl per run; None: <work_dir>/traces
    image: str = NODE_IMAGE  # pinned by digest, like every image that runs repository code
    push_policy: PushPolicy = "approve_first"
    auto_rule: AutoRule = "off"  # Settings.auto_rule: off unless set (verification/auto_rule.py)
    bot_login: str | None = None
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


_current: Runtime | None = None


def configure(runtime: Runtime) -> None:
    global _current
    _current = runtime


def current() -> Runtime:
    if _current is None:
        raise RuntimeError("ddra.workflows.runtime.configure() was not called")
    return _current
