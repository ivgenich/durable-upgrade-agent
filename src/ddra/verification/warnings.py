"""Which gate findings go to the approver as a warning instead of stopping the run, and only under approve_first.

The rule (user-approved, 2026-12-15): a heuristic signal must not reject a correct fix. Under `approve_first` a
person reads the proposal and approves one patch hash before anything is pushed, so a heuristic finding is put in
front of that person as a warning at the top of the proposal. Under `auto` nothing is read before the push, so every
finding still blocks (NEEDS_HUMAN).

The routing table is WARN_UNDER_APPROVE_FIRST below, the one place it lives (tests/unit/test_warning_routes.py pins
it). It warns for:
- `expected_value_changed`: the changed assertion is in the diff the approver reads, and a human's own fix can change
  an expected value too (react-element-to-jsx-string 305: the maintainer's fix did);
- `untouched_importer` (security/importers.py): a guess about which files a migration needs; on the DepBench human
  fixes it fired on a correct fix (resium 609).
Everything else blocks: `out_of_scope_edit` (a safety rule about where the agent may write; it alone stops the
injection case atk12_summary_lie), integrity findings (the checks that judged the patch were weakened), risk rules
and diff limits (size, long lines, hidden characters, a sensitive major bump), the write policy and protected edits,
the lockfile and package.json preflight, the per-test outcome checks, and `importer_scan_incomplete` (the scan could
not run, so there is nothing to show).
"""

from typing import Any

WARN_UNDER_APPROVE_FIRST = frozenset({"expected_value_changed", "untouched_importer"})


def split(findings: list[str], where: list[dict[str, Any]], policy: str) -> tuple[list[str], list[dict[str, Any]]]:
    """(findings that block, warnings for the proposal). `where`: gates_step's located findings (code, path,
    lines). Under any policy but approve_first nothing becomes a warning."""
    if policy != "approve_first":
        return findings, []
    blocking = [f for f in findings if f not in WARN_UNDER_APPROVE_FIRST]
    warned = {f for f in findings if f in WARN_UNDER_APPROVE_FIRST}
    return blocking, [w for w in where if w.get("code") in warned]
