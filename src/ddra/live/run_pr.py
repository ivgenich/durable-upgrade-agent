"""`ddra-live <owner/repo> <pr>`: run one real PR end to end with the real model, never merging.

Waits on GitHub by polling (no webhook endpoint needed for a demo). Safe to stop and start again: the run resumes.
Reads the same Settings as ddra-serve (DDRA_* / ANTHROPIC_API_KEY in the environment, `.env`, then
~/.config/ddra/ddra.env): App, model, effort, push policy (approve_first; DDRA_PUSH_POLICY=auto is read but turned
off), limits and work dir. Set DDRA_FAILPOINT to kill the process at a named point for the live kill test.
"""

import argparse
import sys

from dbos import DBOS, SetWorkflowID

from ddra.agent.anthropic_provider import AnthropicProvider, make_client
from ddra.core import keychain
from ddra.core.config import Settings
from ddra.core.images import NODE_IMAGE
from ddra.github.event_router import refusal
from ddra.live.github_app import app_from
from ddra.pricing import load_prices
from ddra.sandbox import check_limits
from ddra.storage import runs
from ddra.storage.db import connect
from ddra.storage.migrate import migrate
from ddra.workflows import runtime
from ddra.workflows.dbos_setup import dbos_config
from ddra.workflows.pr_workflow import pr_run
from ddra.workflows.workflow_health import DBOSWorkflows


def live_runtime(settings: Settings, *, model: str, database_url: str, poll_s: float) -> runtime.Runtime:
    """The Runtime ddra-live runs with: the settings' key, push policy, limits and work dir, plus polling."""
    api_key = settings.anthropic_api_key.get_secret_value() if settings.anthropic_api_key else None
    github, bot = app_from(settings)
    # Same check limits as ddra-serve (create_app): the work tmpfs size and how many checks run at once.
    check_limits.configure(
        work_bytes=settings.check_work_bytes,
        max_concurrent=settings.max_concurrent_checks,
        max_installs=settings.max_concurrent_installs,
    )
    return runtime.Runtime(
        provider=AnthropicProvider(make_client(api_key=api_key), model=model, effort=settings.effort),
        prices=load_prices(),
        database_url=database_url,
        github=github,
        work_dir=settings.work_dir.expanduser() / "live",
        image=NODE_IMAGE,
        push_policy=settings.push_policy,
        auto_rule=settings.auto_rule,
        bot_login=bot,
        wait_poll_s=poll_s,
        budget_usd_per_run=settings.budget_usd_per_run,
        budget_usd_per_day=settings.budget_usd_per_day,
        max_llm_calls=settings.max_llm_calls,
        max_tool_calls=settings.max_tool_calls,
    )


def main(argv: list[str] | None = None) -> int:
    settings = keychain.apply(Settings())  # DDRA_SECRETS=keychain: the key and API key from the macOS Keychain
    p = argparse.ArgumentParser(prog="ddra-live", description=__doc__)
    p.add_argument("repo")
    p.add_argument("pr", type=int)
    p.add_argument("--database-url", default=settings.database_url, help="default: DDRA_DATABASE_URL")
    p.add_argument("--model", default=settings.model, help="default: DDRA_MODEL")
    p.add_argument("--poll-s", type=float, default=20.0)
    args = p.parse_args(argv)
    rt = live_runtime(settings, model=args.model, database_url=args.database_url, poll_s=args.poll_s)
    pull = rt.github(args.repo).get(f"/repos/{args.repo}/pulls/{args.pr}")
    if (why := refusal(args.repo, pull)) is not None:  # the same rule ddra-serve applies to webhooks and polls
        raise SystemExit(f"ddra-live: not running on {args.repo}#{args.pr}: {why}")
    with connect(args.database_url) as conn:
        migrate(conn)
        # Resume the PR's active run: after our own push the PR head is our commit, not the run's initial head.
        run = runs.active_for(conn, args.repo, args.pr) or runs.create(
            conn, repo=args.repo, pr_number=args.pr, head_sha=pull["head"]["sha"], base_sha=pull["base"]["sha"]
        )
        conn.commit()
        if run is None:
            raise SystemExit("could not create or find a run for this PR")
        run_id = run.run_id
    runtime.configure(rt)
    DBOS(config=dbos_config(args.database_url, name="ddra-live"))
    DBOS.launch()
    # A run may belong to a process that died holding another executor slot (e.g. a successor started by an earlier
    # ddra-live that exited). DBOS only recovers its own slot at launch, so pick up dead slots' work here too.
    recovered = DBOSWorkflows(args.database_url, name="ddra-live").recover_dead_executors()
    if recovered:
        print(f"recovered pending work of dead executors: {', '.join(recovered)}", flush=True)
    with SetWorkflowID(run_id):
        handle = DBOS.start_workflow(pr_run, run_id)
    print(f"run {run_id}: running; it may stop to wait for an approval comment, CI or a review on the PR", flush=True)
    result = handle.get_result()
    print(result, flush=True)
    # A run that ends SUPERSEDED starts the next run (for the PR's new head) as its own workflow. Follow the chain:
    # shutting DBOS down while that workflow runs would kill it mid-step.
    while isinstance(result, dict) and result.get("successor"):
        print(f"run {result['successor']}: started for the new head", flush=True)
        result = DBOS.retrieve_workflow(result["successor"]).get_result()
        print(result, flush=True)
    DBOS.destroy()
    return 0


if __name__ == "__main__":
    sys.exit(main())
