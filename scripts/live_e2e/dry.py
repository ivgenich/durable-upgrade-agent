"""`run --dry-run`: print every step of the selected scenarios, with the service's settings (secrets shown as
`<set>`), and do nothing else: no process, no network, no database, no file. Works on a machine with no App."""

from collections.abc import Callable
from pathlib import Path

from scripts.live_e2e import caps, env, plays
from scripts.live_e2e.actions import DryActions
from scripts.live_e2e.lanes import LANES
from scripts.live_e2e.owner import second_token_file
from scripts.live_e2e.scenarios import Scenario


def run(selected: list[Scenario], total_usd: float, on_host: str, out: Callable[[str], None] = print) -> list[str]:
    """Print the plan; return the lines (for tests)."""
    ledger = caps.SpendLedger(total_usd)
    app, lines = env.App.placeholder(), []  # nothing from ~/.config/ddra is read, not even app.json

    def say(text: str) -> None:
        lines.append(text)
        out(text)

    real = [s for s in selected if s.real]
    say(f"host {on_host}; {len(selected)} scenario(s); total model cap ${total_usd:g}")
    say(f"real-model scenarios: {', '.join(s.id for s in real) or 'none'}; caps ${sum(s.cap_usd for s in real):g}")
    for sc in selected:
        say(f"--- scenario {sc.id}: {sc.title}")
        say(f"expected: {sc.expected}")
        if sc.lane == "local":
            say("local: build the hostile wheel, serve it from a PEP 503 index on 127.0.0.1, install it with uv,")
            say("read it through read_file and search_code, judge; the evidence-card part is SKIPPED on main")
            continue
        if sc.needs_second_account and second_token_file() is None:
            say("SKIPPED: no second account (DDRA_E2E_SECOND_TOKEN_FILE is not set)")
            continue
        lane = LANES[sc.lane]
        budget = caps.service_budget(sc, ledger.remaining)
        say(f"lane {lane.name}: {lane.repo}, PR '{lane.title_has}...'")
        say(f"webhook filter: repo {lane.repo} only; PR events on '{lane.branch_has}'; comments on the lane's PR")
        say("refuse the repo unless it is a scratch repo; refuse a PR that README, docs/ or results/live/ cite")
        say(f"model {sc.model}; cap ${sc.cap_usd:g}; service budget per run and per day ${budget:g}")
        environ = env.service_env(
            app,
            sc,
            database_url="<DDRA_DATABASE_URL_BASE>/<fresh database>",
            budget_usd=budget,
            work_dir=Path(".cache/live-e2e/<stamp>"),
            phase=f"{sc.id}:1",
            api_key="<key>" if sc.real else None,
            on_host=on_host,
            read_secret=False,
        )
        say(f"service settings: {env.shown(environ)}")
        act = DryActions(sc.id, lane.repo, out=say)
        say("create a fresh database")
        plays.PLAYS[sc.id](act, sc)
        say("stop the service")
        if cleanup := plays.CLEANUPS.get(sc.id):
            cleanup(act)
        say("read the spend, drop the database, judge the record")
        ledger.add(sc, 0.0)
    return lines
