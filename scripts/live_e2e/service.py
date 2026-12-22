"""`python -m scripts.live_e2e.service --port P --request-log PATH --model-log PATH --model real|<script>`:
ddra-serve in webhook mode, as scripts/live_bc/service.py runs it, with the model chosen per scenario.

- a script name (turns.SCRIPTS): the scripted model; ANTHROPIC_API_KEY is dropped before the settings are read.
- real: the production runtime (runtime_factory.build_runtime: the Anthropic model, the push policy and the auto
  rule from the settings), with the provider wrapped so each call is logged and the budget's token counting still
  works (the wrapper is a TokenCounter when the real provider is one).
Both log every GitHub request (scripts/live_bc/reqlog) and every model call (provider class). The waits poll every
DDRA_E2E_WAIT_POLL_S seconds (default 30) instead of 900, so a webhook lost while the service restarts is picked up
within the scenario's time. DDRA_FAILPOINT works as in ddra-serve.
Run alone with `--model real` it spends money with no uncommitted-code check, like ddra-serve; the driver checks.
"""

import argparse
import dataclasses
import os
from pathlib import Path
from typing import Any

import uvicorn

from ddra.agent.mock_provider import MockProvider
from ddra.agent.provider import Provider, TokenCounter
from ddra.app.engine import DBOSEngine
from ddra.app.main import app_github_clients, create_app
from ddra.app.runtime_factory import app_key, build_runtime
from ddra.core.config import Settings
from ddra.core.images import NODE_IMAGE
from ddra.github.app_clients import repo_clients
from ddra.pricing import load_prices
from ddra.workflows.runtime import Runtime
from scripts.live_bc.reqlog import logged
from scripts.live_bc.service import NEEDED, LoggedProvider
from scripts.live_e2e.turns import SCRIPTS

REAL = "real"


class CountingLoggedProvider(LoggedProvider):
    """LoggedProvider that keeps the real provider's token counting, so the budget reserves each call's real worst
    case before it is made (workflows/reserve_steps.py checks isinstance(provider, TokenCounter))."""

    def __init__(self, inner: TokenCounter, path: Path) -> None:
        super().__init__(inner, path)  # type: ignore[arg-type]  # a TokenCounter that is also a Provider
        self.counter = inner
        self.model = inner.model

    @property
    def max_tokens(self) -> int:
        return self.counter.max_tokens

    def count_input_tokens(self, *, system: str, tools: list[dict[str, Any]], messages: list[dict[str, Any]]) -> int:
        return self.counter.count_input_tokens(system=system, tools=tools, messages=messages)


def wrap(inner: Provider, path: Path) -> Provider:
    return CountingLoggedProvider(inner, path) if isinstance(inner, TokenCounter) else LoggedProvider(inner, path)


def settings(model: str) -> Settings:
    if model != REAL:
        os.environ.pop("ANTHROPIC_API_KEY", None)
    cfg = Settings(_env_file=None)  # type: ignore[call-arg]  # pydantic-settings' init option
    missing = [name for name in NEEDED if getattr(cfg, name) is None]
    if model == REAL and cfg.anthropic_api_key is None:
        missing.append("ANTHROPIC_API_KEY")
    if missing:
        raise SystemExit(f"missing settings: {', '.join(missing)} (the matrix driver sets them)")
    if cfg.secrets != "env" or cfg.ingest != "webhook" or cfg.webhook_catch_up_s != 0:
        raise SystemExit("the matrix runs with DDRA_SECRETS=env, DDRA_INGEST=webhook and DDRA_WEBHOOK_CATCH_UP_S=0")
    return cfg


def runtime_for(model: str, request_log: Path, model_log: Path, wait_poll_s: float) -> Any:
    def build(cfg: Settings) -> Runtime:
        assert cfg.github_app_id is not None
        if model == REAL:
            rt = build_runtime(cfg)
            return dataclasses.replace(
                rt,
                provider=wrap(rt.provider, model_log),
                github=logged(rt.github, request_log),
                wait_poll_s=wait_poll_s,
            )
        return Runtime(
            provider=LoggedProvider(MockProvider(SCRIPTS[model]), model_log),
            prices=load_prices(),
            database_url=cfg.database_url,
            github=logged(repo_clients(cfg.github_app_id, app_key(cfg), cfg.github_api_url), request_log),
            work_dir=cfg.work_dir.expanduser() / "runs",
            image=NODE_IMAGE,
            push_policy=cfg.push_policy,
            auto_rule=cfg.auto_rule,
            bot_login=f"{cfg.github_app_slug}[bot]",
            app_id=cfg.github_app_id,  # without it our own status check is read as CI
            wait_poll_s=wait_poll_s,
            budget_usd_per_run=cfg.budget_usd_per_run,
            budget_usd_per_day=cfg.budget_usd_per_day,
            max_llm_calls=cfg.max_llm_calls,
            max_tool_calls=cfg.max_tool_calls,
        )

    return build


def main() -> None:
    p = argparse.ArgumentParser(prog="live_e2e.service", description=__doc__)
    p.add_argument("--port", type=int, required=True)
    p.add_argument("--request-log", type=Path, required=True)
    p.add_argument("--model-log", type=Path, required=True)
    p.add_argument("--model", required=True, choices=[REAL, *SCRIPTS])
    args = p.parse_args()
    cfg = settings(args.model)
    wait_poll_s = float(os.environ.get("DDRA_E2E_WAIT_POLL_S", "30"))
    app = create_app(
        cfg,
        engine=DBOSEngine(cfg, runtime_for(args.model, args.request_log, args.model_log, wait_poll_s)),
        poll_clients=lambda c: logged(app_github_clients(c), args.request_log),
    )
    uvicorn.run(app, host="127.0.0.1", port=args.port)


if __name__ == "__main__":
    main()
