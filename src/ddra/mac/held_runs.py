"""Runs a daily cap holds (storage/admission.py): what the report, the alert and /metrics say about them.

Read from the audit events the admission writes, so a process without the service's settings (the alert jobs) knows
which cap holds a run. With the service stopped, this is what its last pass saw.
"""

from collections import Counter
from dataclasses import dataclass

KINDS = ("all", "account", "repo")  # storage/spend_scope.Cap.kind
_SETTING = {"all": "DDRA_BUDGET_USD_PER_DAY"}  # the other two are entries of the settings file


@dataclass(frozen=True)
class HeldRun:
    run_id: str
    kind: str  # one of KINDS
    cap: str  # whose cap: "all runs", "account <id>", "repo <owner/name>"
    held_s: float


def by_kind(held: list[HeldRun]) -> dict[str, int]:
    found = Counter(h.kind for h in held)
    return {k: found[k] for k in KINDS}


def line(held: list[HeldRun]) -> str:
    """The report's line."""
    oldest = max(held, key=lambda h: h.held_s)
    caps = ", ".join(f"{cap} {n}" for cap, n in sorted(Counter(h.cap for h in held).items()))
    return (
        f"held by a daily cap: {len(held)} ({caps}), the oldest for {oldest.held_s / 3600:.1f} h: {oldest.run_id}"
        " (they start by themselves when the cap has room)"
    )


def alert_texts(held: list[HeldRun], after_s: float) -> list[tuple[str, str]]:
    """(key, text) for each kind of cap that has held a run for over `after_s`."""
    out: list[tuple[str, str]] = []
    for kind in KINDS:
        runs = [h for h in held if h.kind == kind]
        oldest = max(runs, key=lambda h: h.held_s, default=None)
        if oldest is None or oldest.held_s <= after_s:
            continue
        setting = _SETTING.get(kind, "its daily_budget_usd in the settings file")
        text = (
            f"{len(runs)} run(s) held by a daily cap, the oldest for {oldest.held_s / 3600:.1f} h by the cap of "
            f"{oldest.cap}: {oldest.run_id}. They start by themselves when the last 24 hours' spend has room; "
            f"to start them sooner, raise {setting} and restart ddra-serve"
        )
        out.append((f"held:{kind}", text))
    return out
