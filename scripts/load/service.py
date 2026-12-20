"""`python -m scripts.load.service --port P --fake-url URL [--sandbox real|stub] [--stub-check-s S]`: the service
for the burst test.

The real app factory (ddra.app.main.create_app), the real DBOS engine, uvicorn and Postgres, in webhook mode, as
`ddra-serve` runs it. Only the outside world is swapped: GitHub is the fake (tests/fakes, over HTTP) and the model
is the scripted one (no model calls). The webhook catch-up poller lists the fake too. With `--sandbox stub` the
Docker sandbox is replaced by scripts/load/stub_sandbox.py.

Settings come from DDRA_* in the environment only (no env files, so ~/.config/ddra is never read), and
ANTHROPIC_API_KEY is dropped before they are read. The burst driver (scripts/load/burst.py) sets them.
"""

import argparse
import logging
import os
from pathlib import Path
from typing import Any

import httpx
import uvicorn

from ddra.agent.mock_provider import MockProvider
from ddra.app.engine import DBOSEngine
from ddra.app.main import create_app
from ddra.core import repo_settings_file
from ddra.core.config import Settings
from ddra.core.images import NODE_IMAGE
from ddra.core.repo_settings import RepoPolicy
from ddra.github.client import GitHubClient
from ddra.pricing import load_prices
from ddra.workflows.runtime import Runtime
from scripts.load import slot_log, stub_sandbox
from scripts.load.script import SCRIPT


class ScriptedModel(MockProvider):
    """The scripted model without the call record MockProvider keeps (it would grow with every run and skew RSS)."""

    def complete(self, *, system: str, tools: list[dict[str, Any]], messages: list[dict[str, Any]]) -> Any:
        turn = super().complete(system=system, tools=tools, messages=messages)
        self.calls.clear()
        return turn


def fake_clients(fake_url: str) -> Any:
    """repo -> a GitHubClient on the fake, one httpx client per repo, as app_clients.app_access caches them."""
    cache: dict[str, GitHubClient] = {}

    def for_repo(repo: str) -> GitHubClient:
        if repo not in cache:
            cache[repo] = GitHubClient(httpx.Client(timeout=30), api_url=fake_url)
        return cache[repo]

    return for_repo


def runtime_factory(fake_url: str, policy: RepoPolicy) -> Any:
    clients = fake_clients(fake_url)

    def build(cfg: Settings) -> Runtime:
        return Runtime(
            provider=ScriptedModel(SCRIPT),
            prices=load_prices(),
            database_url=cfg.database_url,
            github=clients,
            work_dir=cfg.work_dir.expanduser() / "runs",
            image=NODE_IMAGE,
            push_policy=cfg.push_policy,
            auto_rule=cfg.auto_rule,
            bot_login="ddra-app[bot]",
            budget_usd_per_run=cfg.budget_usd_per_run,
            budget_usd_per_day=cfg.budget_usd_per_day,
            max_llm_calls=cfg.max_llm_calls,
            max_tool_calls=cfg.max_tool_calls,
            repo_policy=policy,
        )

    return build


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="scripts.load.service", description=__doc__)
    p.add_argument("--port", type=int, required=True)
    p.add_argument("--fake-url", required=True)
    p.add_argument("--sandbox", choices=["real", "stub"], default="real")
    p.add_argument("--stub-check-s", type=float, default=0.5)
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    os.environ.pop("ANTHROPIC_API_KEY", None)
    cfg = Settings(_env_file=None, secrets="env", ingest="webhook")  # type: ignore[call-arg]
    if args.sandbox == "stub":
        stub_sandbox.patch(args.stub_check_s)
    if path := os.environ.get("DDRA_LOAD_SLOT_LOG"):
        slot_log.install(Path(path))  # after the stub, which takes the slot through check_limits.slot too
    policy = repo_settings_file.from_settings(cfg)
    app = create_app(
        cfg,
        engine=DBOSEngine(cfg, runtime_factory(args.fake_url, policy)),
        poll_clients=lambda _cfg: fake_clients(args.fake_url),
    )
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning", access_log=False)


if __name__ == "__main__":
    main()
