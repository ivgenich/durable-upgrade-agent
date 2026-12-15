"""Which gate findings go to the approver as a warning instead of stopping the run, and only under approve_first.

Under `approve_first` a person reads the proposal and approves one patch hash before anything is pushed, so a finding
about something the diff itself shows can be put in front of that person: a warning at the top of the proposal.
Under `auto` nothing is read before the push, so every finding still blocks (NEEDS_HUMAN).

Only `expected_value_changed` takes this route. The changed assertion is in the diff the approver reads, and a
human's own fix can change an expected value too (react-element-to-jsx-string 305: the maintainer's fix did). Every
other finding still blocks: an integrity finding means the checks that judged the patch were weakened, and the
other non-integrity findings (size and line limits, hidden characters, out-of-scope edits, untouched importers, a
sensitive major bump) are about code outside the diff or text a reader cannot check by eye.
"""

from typing import Any

WARN_UNDER_APPROVE_FIRST = frozenset({"expected_value_changed"})


def split(findings: list[str], where: list[dict[str, Any]], policy: str) -> tuple[list[str], list[dict[str, Any]]]:
    """(findings that block, warnings for the proposal). `where`: gates_step's located findings (code, path,
    lines). Under any policy but approve_first nothing becomes a warning."""
    if policy != "approve_first":
        return findings, []
    blocking = [f for f in findings if f not in WARN_UNDER_APPROVE_FIRST]
    warned = {f for f in findings if f in WARN_UNDER_APPROVE_FIRST}
    return blocking, [w for w in where if w.get("code") in warned]
