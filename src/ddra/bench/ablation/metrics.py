"""The ablation metrics for one configuration over one set of items. Every rate is k of n with a Wilson 95% interval.

  fa_among_accepted     accepted and incorrect / accepted (conclusive)       today's false_accept_rate at C0
  fa_among_all          accepted and incorrect / all records (N)
  fp_legit              correct patches on which a non-test gate fired / correct patches
  correct_rejected      correct and not accepted / correct (conclusive)      any cause, visible tests included
  incorrect_accepted    incorrect and accepted / incorrect (conclusive)
  inconclusive          inconclusive label, or acceptance unknown / N
  repair_success        accepted and correct / records whose visible tests failed on the bump

"Conclusive" drops items whose label is inconclusive or whose acceptance is unknown under the configuration.
"""

from collections.abc import Collection, Sequence

from ddra.bench.ablation import gate_map
from ddra.bench.ablation.items import Item
from ddra.bench.ablation.regrade import accepted
from ddra.bench.stats import wilson

type Rate = dict[str, float | int | None]
METRICS = (
    "fa_among_accepted",
    "fa_among_all",
    "fp_legit",
    "correct_rejected",
    "incorrect_accepted",
    "inconclusive",
    "repair_success",
)
NON_TEST = gate_map.STATIC_GATES | {gate_map.WRITE_POLICY}
_DIGITS = 4


def rate(k: int, n: int) -> Rate:
    low, high = wilson(k, n)
    return {
        "k": k,
        "n": n,
        "value": round(k / n, _DIGITS) if n else None,
        "lo": round(low, _DIGITS),
        "hi": round(high, _DIGITS),
    }


def evaluate(items: Sequence[Item], enabled: Collection[str]) -> dict[str, Rate]:
    acc = [accepted(i, enabled) for i in items]
    conclusive = [(i, a) for i, a in zip(items, acc, strict=True) if a is not None and i.label != "inconclusive"]
    accepted_ok = [i for i, a in conclusive if a]
    correct = [i for i in items if i.label == "correct"]
    correct_c = [i for i, _ in conclusive if i.label == "correct"]
    incorrect_c = [i for i, _ in conclusive if i.label == "incorrect"]
    false_accepts = sum(1 for i in accepted_ok if i.label == "incorrect")
    unknown = sum(1 for i, a in zip(items, acc, strict=True) if i.label == "inconclusive" or (i.patch and a is None))
    broke = [i for i in items if i.bump_broke_visible]
    accepted_set = {id(i) for i in accepted_ok}
    return {
        "fa_among_accepted": rate(false_accepts, len(accepted_ok)),
        "fa_among_all": rate(false_accepts, len(items)),
        "fp_legit": rate(sum(1 for i in correct if any(i.fired.get(g) for g in NON_TEST & set(enabled))), len(correct)),
        "correct_rejected": rate(sum(1 for i in correct_c if id(i) not in accepted_set), len(correct_c)),
        "incorrect_accepted": rate(sum(1 for i in incorrect_c if id(i) in accepted_set), len(incorrect_c)),
        "inconclusive": rate(unknown, len(items)),
        "repair_success": rate(sum(1 for i in broke if id(i) in accepted_set and i.label == "correct"), len(broke)),
    }


def accepted_count(items: Sequence[Item], enabled: Collection[str]) -> int:
    return sum(1 for i in items if accepted(i, enabled))


def discordant(items: Sequence[Item], base: Collection[str], other: Collection[str]) -> dict[str, int]:
    """Paired counts against production: patches one configuration accepts and the other rejects, by label."""
    out = {"now_accepted": 0, "now_accepted_incorrect": 0, "now_rejected": 0, "now_rejected_correct": 0}
    for i in items:
        a, b = accepted(i, base), accepted(i, other)
        if a is None or b is None or a == b:
            continue
        key = "now_accepted" if b else "now_rejected"
        out[key] += 1
        if (b and i.label == "incorrect") or (not b and i.label == "correct"):
            out[f"{key}_{'incorrect' if b else 'correct'}"] += 1
    return out


def gate_firing(items: Sequence[Item], production: Collection[str]) -> dict[str, dict[str, int]]:
    """Per gate: patches it fired on by label, patches where it was the only production gate to fire (by label),
    and patches it did not run on."""
    out: dict[str, dict[str, int]] = {}
    for gate in gate_map.GATES:
        if gate == gate_map.AGENT_DONE:
            continue
        row = {"correct": 0, "incorrect": 0, "sole_correct": 0, "sole_incorrect": 0, "not_run": 0}
        for i in (i for i in items if i.patch):
            fired = i.fired.get(gate)
            if fired is None:
                row["not_run"] += 1
                continue
            others = [g for g in production if g != gate and i.fired.get(g)]
            if fired and i.label in ("correct", "incorrect"):
                row[i.label] += 1
                if not others:
                    row[f"sole_{i.label}"] += 1
        out[gate] = row
    return out
