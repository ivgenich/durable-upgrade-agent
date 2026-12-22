"""`python -m scripts.live_bc.service --port P --request-log PATH --model-log PATH`: ddra-serve in webhook mode with
a scripted model.

Everything else is the production service: create_app, the DBOS engine, the drainer, the webhook endpoint, the
catch-up poller and the real App's installation tokens. Only the Runtime's provider is the scripted one
(script.TURNS), so no model is called and no Anthropic key is read: Settings is built without env files, and any
ANTHROPIC_API_KEY in the environment is dropped before that. Each provider call appends its class name and phase to
the model log, so the evidence records the provider the runtime used, not a fixed string. DDRA_FAILPOINT works as
in ddra-serve.
"""

import argparse
import json
import os
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import uvicorn

from ddra.agent.mock_provider import MockProvider
from ddra.agent.provider import Provider, Turn
from ddra.app.engine import DBOSEngine
from ddra.app.main import app_github_clients, create_app
from ddra.app.runtime_factory import app_key
from ddra.core.config import Settings
from ddra.core.images import NODE_IMAGE
from ddra.github.app_clients import repo_clients
from ddra.pricing import load_prices
from ddra.workflows.runtime import Runtime
from scripts.live_bc.reqlog import PHASE_ENV, logged
from scripts.live_bc.script import TURNS

NEEDED = ("github_app_id", "github_app_slug", "github_private_key_path", "webhook_secret")


def settings() -> Settings:
    os.environ.pop("ANTHROPIC_API_KEY", None)
    cfg = Settings(_env_file=None)  # type: ignore[call-arg]  # pydantic-settings' init option
    missing = [name for name in NEEDED if getattr(cfg, name) is None]
    if missing:
        raise SystemExit(f"missing settings: {', '.join(missing)} (scripts/live_checks_bc.sh exports them)")
    if cfg.secrets != "env" or cfg.ingest != "webhook":
        raise SystemExit("this check runs with DDRA_SECRETS=env and DDRA_INGEST=webhook")
    return cfg


class LoggedProvider:
    """A provider that appends one line per call to `path`: when, the phase, and the wrapped provider's class."""

    def __init__(self, inner: Provider, path: Path) -> None:
        self.inner = inner
        self.path = path

    def complete(self, *, system: str, tools: list[dict[str, Any]], messages: list[dict[str, Any]]) -> Turn:
        line = {
            "ts": round(time.time(), 3),
            "phase": os.environ.get(PHASE_ENV, ""),
            "provider": type(self.inner).__name__,
        }
        with self.path.open("a") as f:
            f.write(json.dumps(line) + "\n")
        return self.inner.complete(system=system, tools=tools, messages=messages)


def scripted_runtime(request_log: Path, model_log: Path) -> Callable[[Settings], Runtime]:
    def build(cfg: Settings) -> Runtime:
        assert cfg.github_app_id is not None
        return Runtime(
            provider=LoggedProvider(MockProvider(TURNS), model_log),
            prices=load_prices(),
            database_url=cfg.database_url,
            github=logged(repo_clients(cfg.github_app_id, app_key(cfg), cfg.github_api_url), request_log),
            work_dir=cfg.work_dir.expanduser() / "runs",
            image=NODE_IMAGE,
            push_policy=cfg.push_policy,
            bot_login=f"{cfg.github_app_slug}[bot]",
            app_id=cfg.github_app_id,  # without it our own status check is read as CI
            budget_usd_per_run=cfg.budget_usd_per_run,
            budget_usd_per_day=cfg.budget_usd_per_day,
            max_llm_calls=cfg.max_llm_calls,
            max_tool_calls=cfg.max_tool_calls,
        )

    return build


def main() -> None:
    p = argparse.ArgumentParser(prog="live_bc.service", description=__doc__)
    p.add_argument("--port", type=int, default=8011)
    p.add_argument("--request-log", type=Path, required=True)
    p.add_argument("--model-log", type=Path, required=True)
    args = p.parse_args()
    cfg = settings()
    app = create_app(
        cfg,
        engine=DBOSEngine(cfg, scripted_runtime(args.request_log, args.model_log)),
        poll_clients=lambda c: logged(app_github_clients(c), args.request_log),
    )
    uvicorn.run(app, host="127.0.0.1", port=args.port)


if __name__ == "__main__":
    main()
