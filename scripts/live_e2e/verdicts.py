"""A scenario's verdict: its own rule's checks plus the model and spend checks every scenario shares. Pure.

PASS when every check holds; FAIL otherwise, with the checks that failed. SKIPPED is decided before a run (a
missing second account) and never by a rule. NOT RUN: the scenario's trigger never happened (no run started, or
Dependabot did not act); nothing about ddra is judged then, so it is never a FAIL.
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
        return {"result": NOT_RUN, "reason": str(record["not_run"]), "checks": {}, "failed": []}
    checks = {**RULES[scenario.id](record, bot), **model_checks(scenario, record)}
    failed = [name for name, ok in checks.items() if not ok]
    return {"result": FAIL if failed else PASS, "checks": checks, "failed": failed}


def skipped(reason: str) -> dict[str, Any]:
    return {"result": SKIPPED, "reason": reason, "checks": {}, "failed": []}
