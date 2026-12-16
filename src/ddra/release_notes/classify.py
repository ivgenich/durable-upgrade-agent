"""One edge input's verdict: PASS, FAIL or INCONCLUSIVE. The expected result has one of two sources only.

- documented: the notes write the result next to the call (`// => value`). The new version must give it.
- old version: the entry is not marked breaking, so compatibility is expected. The new version must give what the
  old version gave for the same input (the same value, or a throw of the same error name).
Otherwise the case is INCONCLUSIVE, with the reason: a breaking entry with no documented result, an old result that
is not a plain value or throw, a call that did not run, or a name that one of the versions does not export.

An observation is what the probe printed for one call: `{"kind": "value", "json": ...}`, `{"kind": "threw",
"name": ...}`, or another kind (`missing`, `unserialisable`, `too_long`, `timeout`); None when the probe gave
nothing for it.
"""

from dataclasses import asdict, dataclass
from typing import Any

from ddra.release_notes.candidates import Candidate

PASS, FAIL, INCONCLUSIVE = "PASS", "FAIL", "INCONCLUSIVE"
Observation = dict[str, Any] | None
_COMPARABLE = frozenset({"value", "threw"})


@dataclass(frozen=True)
class EdgeCase:
    source: dict[str, Any]  # version, line, breaking, call (as written in the cleaned notes)
    input: dict[str, Any]  # callee, args
    expected: dict[str, Any] | None  # {"from": "documented" | "old version", "result": observation}
    actual: Observation
    classification: str
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _same(a: dict[str, Any], b: dict[str, Any]) -> bool:
    key = "json" if a.get("kind") == "value" else "name"
    return a.get("kind") == b.get("kind") and a.get(key) == b.get(key)


def _verdict(c: Candidate, old: Observation, new: Observation) -> tuple[dict[str, Any] | None, str, str]:
    want: dict[str, Any]
    if c.documented is not None:
        source, want = "documented", {"kind": "value", "json": c.documented}
    elif c.breaking:
        return None, INCONCLUSIVE, "breaking entry and no documented result"
    elif old is None or old.get("kind") not in _COMPARABLE:
        return None, INCONCLUSIVE, f"old version gave no comparable result ({(old or {}).get('kind', 'not run')})"
    else:
        source, want = "old version", old
    expected: dict[str, Any] = {"from": source, "result": want}
    if new is None or new.get("kind") not in _COMPARABLE:
        return expected, INCONCLUSIVE, f"new version gave no comparable result ({(new or {}).get('kind', 'not run')})"
    if _same(want, new):
        return expected, PASS, "new version matches the expected result"
    return expected, FAIL, f"new version differs from the {source} result"


def classify(c: Candidate, old: Observation, new: Observation) -> EdgeCase:
    expected, verdict, reason = _verdict(c, old, new)
    return EdgeCase(
        source={"version": c.version, "line": c.line, "breaking": c.breaking, "call": c.call},
        input={"callee": c.callee, "args": c.args},
        expected=expected,
        actual=new,
        classification=verdict,
        reason=reason,
    )
