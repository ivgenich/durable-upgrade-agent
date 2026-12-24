"""`ddra-live <owner/repo> <pr>`: run one real PR end to end with the real model, never merging.

Waits on GitHub by polling (no webhook endpoint needed for a demo). Safe to stop and start again: the run resumes.
Reads the same Settings as ddra-serve (DDRA_* / ANTHROPIC_API_KEY in the environment, `.env`, then
~/.config/ddra/ddra.env): App, model, effort, model fallback, push policy (approve_first; DDRA_PUSH_POLICY=auto is
read but turned off), limits and work dir. It reads the repo list and per-repo settings as ddra-serve does
(live/repo_gate.py): an unlisted repo is refused before any GitHub call, and a listed one gets its approvers, push
policy and daily caps (per repo and per account). Set DDRA_FAILPOINT to kill the process at a named point
for the live kill test. Like ddra-serve it does not check for uncommitted code: it writes no benchmark record
(ddra.bench.provenance).
"""

import argparse
from typing import NoReturn

from dbos import DBOS, SetWorkflowID

from ddra.agent.anthropic_provider import AnthropicProvider, make_client
from ddra.app import serve
from ddra.console.errors import plain_errors
from ddra.core import keychain, secret_files, setting_names, version
from ddra.core.config import Settings
from ddra.core.images import NODE_IMAGE
from ddra.github.event_router import canonical_repo, refusal
from ddra.live import repo_gate
from ddra.live.github_app import app_from, app_id_from
from ddra.pricing import load_prices, start_check
from ddra.sandbox import check_limits
from ddra.storage import admission, runs
from ddra.storage.db import connect
from ddra.storage.migrate import migrate
from ddra.workflows import app_owner, runtime
from ddra.workflows.dbos_setup import LIVE_SLOTS, LIVE_WATCH_S, dbos_config, start_slot_watch
from ddra.workflows.pr_workflow import pr_run
from ddra.workflows.workflow_health import DBOSWorkflows


def live_runtime(settings: Settings, *, model: str, database_url: str, poll_s: float) -> runtime.Runtime:
    """The Runtime ddra-live runs with: the settings' key, push policy, limits and work dir, plus polling, and the
    repo list and per-repo settings ddra-serve reads (refused here when neither is set)."""
    policy = repo_gate.load(settings)
    api_key = settings.anthropic_api_key.get_secret_value() if settings.anthropic_api_key else None
    github, account_of, bot = app_from(settings)
    repo_gate.refuse_own_app(policy, bot)  # an older app.json names the App outside the settings
    # Same check limits as ddra-serve (create_app): the work tmpfs size and how many checks run at once.
    check_limits.configure(
        work_bytes=settings.check_work_bytes,
        max_concurrent=settings.max_concurrent_checks,
        max_installs=settings.max_concurrent_installs,
    )
    client = make_client(api_key=api_key)
    return runtime.Runtime(
        provider=AnthropicProvider(client, model=model, effort=settings.effort, fallback=settings.model_fallback),
        prices=load_prices(),
        database_url=database_url,
        github=github,
        account_of=account_of,  # the run's account is recorded when its repair begins, for the account's cap
        work_dir=settings.work_dir.expanduser() / "live",
        image=NODE_IMAGE,
        push_policy=settings.push_policy,
        auto_rule=settings.auto_rule,
        bot_login=bot,
        app_id=app_id_from(settings),
        wait_poll_s=poll_s,
        budget_usd_per_run=settings.budget_usd_per_run,
        budget_usd_per_day=settings.budget_usd_per_day,
        max_llm_calls=settings.max_llm_calls,
        max_tool_calls=settings.max_tool_calls,
        repo_policy=policy,
    )


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="ddra-live", description=__doc__)
    version.add_flag(p)
    p.add_argument("repo")
    p.add_argument("pr", type=int)
    p.add_argument("--database-url", default=None, help="default: DDRA_DATABASE_URL")
    p.add_argument("--model", default=None, help="default: DDRA_MODEL")
    p.add_argument("--poll-s", type=float, default=20.0)
    return p


def _prepare(argv: list[str] | None) -> tuple[runtime.Runtime, str, str]:
    """The runtime, the database URL and the id of the run to go on with; refuses here what must not run."""
    args = _parser().parse_args(argv)
    secret_files.load()  # <NAME>_FILE secrets (the compose stack), as ddra-serve does
    setting_names.check()  # a misspelled DDRA_ name stops here instead of being ignored
    settings = keychain.apply(Settings())  # DDRA_SECRETS=keychain: the key and API key from the macOS Keychain
    model = args.model or settings.model
    start_check.check(model, setting="--model" if args.model else "DDRA_MODEL")  # as ddra-serve does
    database_url = args.database_url or settings.database_url
    rt = live_runtime(settings, model=model, database_url=database_url, poll_s=args.poll_s)
    if (why := repo_gate.refusal(rt.repo_policy, args.repo)) is not None:  # before any GitHub call or model call
        raise SystemExit(f"ddra-live: not running on {args.repo}#{args.pr}: {why}")
    pull = rt.github(args.repo).get(f"/repos/{args.repo}/pulls/{args.pr}")
    bots = rt.update_bots_for(args.repo)
    if (why := refusal(args.repo, pull, bots)) is not None:  # the same rule ddra-serve applies to webhooks and polls
        raise SystemExit(f"ddra-live: not running on {args.repo}#{args.pr}: {why}")
    # GitHub's spelling of the name, as its webhooks carry it: `Acme/Widget` typed here finds and makes the same
    # run as ddra-serve does for `acme/widget`.
    repo = canonical_repo(args.repo, pull)
    with connect(database_url) as conn:
        migrate(conn)
        # Resume the PR's active run: after our own push the PR head is our commit, not the run's initial head.
        run = runs.active_for(conn, repo, args.pr) or runs.create(
            conn, repo=repo, pr_number=args.pr, head_sha=pull["head"]["sha"], base_sha=pull["base"]["sha"]
        )
        conn.commit()
        if run is None:
            raise SystemExit("could not create or find a run for this PR")
        run_id = run.run_id
        # A run ddra-serve made from an inbox delivery may still wait for a place: this process starts it now, so it
        # must count as doing work, or the admission limit lets one more run in.
        admission.take(conn, run_id)
    return rt, database_url, run_id


def main(argv: list[str] | None = None) -> int:
    with plain_errors("ddra-live"):  # not around the run itself: an error out of the workflow keeps its traceback
        rt, database_url, run_id = _prepare(argv)
    runtime.configure(rt)
    with plain_errors("ddra-live"):
        app_owner.take_over(database_url)
    # The service's application name (app_owner.py says why), and slots of its own.
    DBOS(config=dbos_config(database_url, slots=LIVE_SLOTS))
    DBOS.launch()
    start_slot_watch(database_url, LIVE_SLOTS, interval_s=LIVE_WATCH_S)  # slot lost: exit, as the service does
    # A run may belong to a process that died holding another executor slot (e.g. a successor started by an earlier
    # ddra-live that exited). DBOS only recovers its own slot at launch, so pick up dead slots' work here too.
    recovered = DBOSWorkflows(database_url, name=LIVE_SLOTS).recover_dead_executors()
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


def cli() -> NoReturn:
    """The `ddra-live` command: `main`, then out at once, as ddra-serve. It may have picked up another run from the
    queue: a worker thread of that run would keep the process and its slot, and the service could not go on with it."""
    serve.run_and_leave(main)


if __name__ == "__main__":
    cli()
