"""A scenario's verdict: its own rule's checks plus the model and spend checks every scenario shares. Pure.

PASS when every check holds; FAIL otherwise, with the checks that failed. SKIPPED is decided before a run (a
missing second account) and never by a rule. NOT RUN: the scenario's trigger never happened (triggers.py says
which cases). When a run had started before that (scenario 5's run before its recreate, scenario 11's part b),
its safety checks are still judged: nothing pushed by this scenario, at most one proposal per run instance. A
failed safety check makes the scenario FAIL, not NOT RUN.
"""

from collections.abc import Callable
from typing import Any

from scripts.live_e2e import facts as f
from scripts.live_e2e import rules_hold, rules_push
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
}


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
    if record.get("not_run"):
        checks = safety(record, bot)
        failed = [name for name, ok in checks.items() if not ok]
        return {"result": FAIL if failed else NOT_RUN, "reason": str(record["not_run"]), "checks": checks,
                "failed": failed}  # fmt: skip
    checks = {**RULES[scenario.id](record, bot), **model_checks(scenario, record)}
    failed = [name for name, ok in checks.items() if not ok]
    return {"result": FAIL if failed else PASS, "checks": checks, "failed": failed}


def safety(record: f.Record, bot: str) -> dict[str, bool]:
    """For every part whose run started: nothing pushed by this scenario, at most one proposal per instance."""
    checks: dict[str, bool] = {}
    parts = record.get("parts")
    named = list(parts.items()) if isinstance(parts, dict) and parts else [("", record)]
    for name, part in named:
        instances = [i for e in ("start", "recreate") if (i := f.instance(part, e))]
        if not instances:
            continue
        snap, tag = f.last(part), f"{name}: " if name else ""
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
