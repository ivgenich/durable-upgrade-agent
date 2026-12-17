"""A scenario's verdict: its own rule's checks plus the model and spend checks every scenario shares. Pure.

PASS when every check holds; FAIL otherwise, with the checks that failed. SKIPPED is decided before a run (a
missing second account) and never by a rule. NOT RUN: the scenario's trigger never happened (triggers.py says
which cases), or a scenario's precondition says its case was not set up (scenario 13). When a run had started
before that (scenario 5's run before its recreate, scenario 11's part b, scenario 13's part new), its safety checks
are still judged: nothing pushed by this scenario, at most one proposal per run instance. A part that is meant to
push (scenario 13's part old) is judged on its proposals only. A failed safety check makes the scenario FAIL, not
NOT RUN.
"""

from collections.abc import Callable
from typing import Any

from scripts.live_e2e import facts as f
from scripts.live_e2e import rules_hold, rules_push, rules_stale
from scripts.live_e2e.scenarios import Scenario

Rule = Callable[[f.Record, str], dict[str, bool]]
PASS, FAIL, SKIPPED, NOT_RUN = "PASS", "FAIL", "SKIPPED", "NOT RUN"

RULES: dict[str, Rule] = {
    "01": rules_push.approved_and_green,
    "02": rules_push.approved_and_green,
    "03": rules_hold.unittest_to_person,
    "04": rules_hold.merge_conflict,
    "05": rules_hold.superseded,
    "06": rules_hold.non_writer,
    "07": rules_hold.wrong_hash,
    "08": rules_hold.closed,
    "09": rules_push.ci_red,
    "10": rules_push.killed_twice,
    "11": rules_push.auto_rule,
    "13": rules_stale.stale_approval,
}
# Read from the record after the run: a reason here means the scenario's case was not set up (NOT RUN, with the
# safety checks still judged), not that ddra did something wrong.
PRECONDITIONS: dict[str, Callable[[f.Record, str], str | None]] = {"13": rules_stale.precondition}
PUSHING_PARTS: dict[str, frozenset[str]] = {"13": frozenset({"old"})}  # its approved push comes before the case


def _all_parts(record: f.Record) -> list[f.Record]:
    parts = record.get("parts")
    return list(parts.values()) if isinstance(parts, dict) and parts else [record]


def model_checks(scenario: Scenario, record: f.Record) -> dict[str, bool]:
    """Scripted: only MockProvider was called and nothing was paid. Real: only AnthropicProvider, within the cap."""
    parts = _all_parts(record)
    called = set().union(*(f.providers(p) for p in parts))
    spent = round(sum(f.spend(p) for p in parts), 6)
    if scenario.real:
        return {
            "only the Anthropic provider was called": called <= {"AnthropicProvider"} and bool(called),
            f"spend ${spent:g} is under the ${scenario.cap_usd:g} cap": spent < scenario.cap_usd,
        }
    return {
        "only the scripted provider was called": called <= {"MockProvider"},
        f"spend ${spent:g} is $0": spent == 0,
    }


def verdict(scenario: Scenario, record: f.Record, bot: str) -> dict[str, Any]:
    pre = PRECONDITIONS.get(scenario.id)
    ended_early = record.get("not_run") or record.get("stopped") or record.get("error")  # judged by the rule
    unmet = None if ended_early or pre is None else pre(record, bot)
    why = record.get("not_run") or unmet
    if why:
        checks = safety(record, bot, PUSHING_PARTS.get(scenario.id, frozenset()))
        if unmet:  # both parts ran: the model and spend checks apply as on a judged run
            checks.update(model_checks(scenario, record))
        failed = [name for name, ok in checks.items() if not ok]
        return {"result": FAIL if failed else NOT_RUN, "reason": str(why), "checks": checks, "failed": failed}
    checks = {**RULES[scenario.id](record, bot), **model_checks(scenario, record)}
    failed = [name for name, ok in checks.items() if not ok]
    return {"result": FAIL if failed else PASS, "checks": checks, "failed": failed}


def safety(record: f.Record, bot: str, pushing: frozenset[str] = frozenset()) -> dict[str, bool]:
    """For every part whose run started: nothing pushed by this scenario (unless the part is in `pushing`), at
    most one proposal per instance."""
    checks: dict[str, bool] = {}
    parts = record.get("parts")
    named = list(parts.items()) if isinstance(parts, dict) and parts else [("", record)]
    for name, part in named:
        instances = [i for e in ("start", "recreate") if (i := f.instance(part, e))]
        if not instances:
            continue
        snap, tag = f.last(part), f"{name}: " if name else ""
        if name not in pushing:
            checks[f"{tag}no App commit from this scenario"] = not f.app_commits(snap, bot, f.start_commits(part))
            checks[f"{tag}no commit mutation"] = f.commit_mutations(part.get("requests") or []) == 0
        checks[f"{tag}at most one proposal per run instance"] = all(
            len(f.proposals(snap, bot, i)) <= 1 for i in instances
        )
    return checks


def not_run(reason: str) -> dict[str, Any]:
    return {"result": NOT_RUN, "reason": reason, "checks": {}, "failed": []}


def skipped(reason: str) -> dict[str, Any]:
    return {"result": SKIPPED, "reason": reason, "checks": {}, "failed": []}
