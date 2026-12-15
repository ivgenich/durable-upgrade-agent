"""Acceptance of one item under a set of enabled gates, and the check that production reproduces the records.

Static gates run after the agent and never feed back to it, so dropping one after the fact is exact. Visible tests
are also the agent's loop signal: dropping them here changes the accept decision only, not what the agent did.
"""

from collections.abc import Collection, Iterable

from ddra.bench.ablation import gate_map
from ddra.bench.ablation.configs import Config
from ddra.bench.ablation.items import Item


def accepted(item: Item, enabled: Collection[str]) -> bool | None:
    """True: every enabled gate passed. None: a patch whose visible tests were needed but never run."""
    if not item.patch:
        return False
    if any(item.fired.get(g) for g in enabled):
        return False
    if gate_map.VISIBLE in enabled and item.fired.get(gate_map.VISIBLE) is None:
        return None
    return True


def fired_gates(item: Item, gates: Iterable[str] = gate_map.GATES) -> list[str]:
    return [g for g in gates if item.fired.get(g)]


def mismatches(items: Iterable[Item], production: Config) -> list[str]:
    """Items where the production configuration does not give the recorded `gates_passed` / `accepted`."""
    return [
        f"{i.dataset}/{i.file}: recorded {i.recorded_accept}, re-graded {got}"
        for i in items
        if (got := accepted(i, production.enabled)) is not i.recorded_accept
    ]
