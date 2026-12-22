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

Two more routes, both under approve_first only (npm-outcomes-design.md, sections 5 and 6):
- `test_removed_declared` (verification.declared): a test the agent says it removed on purpose. The approver sees
  the agent's reason. It can only send a run to a person: it never removes another finding.
- WARN_WHEN_OUTCOMES_CLEAN (`test_skip_added`, `test_file_deleted`, `process_exit_added`): text rules for what the
  per-test check now sees directly (a skipped, deleted or cut-short test is a lost or missing test there). They warn
  only when the run's status is `per_test` and the per-test comparison found nothing at all; otherwise they block
  as before. A declared removal counts as a finding here, so these still block next to one.
- `npm_report_missing` (verification.npm_compare): the npm per-test check got a report on base but not on head or
  head + patch. The npm check is evidence only, so this warns and never blocks; it still counts as a finding for
  the rule above.

Three notes are shown and are never findings, so they block under no policy: a declaration that names an unknown test
(`declared_test_unknown`), a patch that edits only files that look like tests (`patch_edits_only_tests`,
security/tests_only.py), and a patch that edits a helper in a test folder (`patch_edits_test_helper`,
security/helper_edits.py).
"""

from collections.abc import Sequence
from typing import Any

from ddra.verification.declared import CODE as DECLARED_REMOVAL
from ddra.verification.declared import UNKNOWN as DECLARED_UNKNOWN
from ddra.verification.npm_compare import REPORT_MISSING as NPM_REPORT_MISSING
from ddra.verification.outcomes import CHECKED

WARN_UNDER_APPROVE_FIRST = frozenset({"expected_value_changed", "untouched_importer"})
TESTS_ONLY = "patch_edits_only_tests"  # security/tests_only.py makes it (security may import this package)
TEST_HELPER = "patch_edits_test_helper"  # security/helper_edits.py makes it
NOTES = frozenset({DECLARED_UNKNOWN, TESTS_ONLY, TEST_HELPER})  # shown to the approver, never a finding
WARN_WHEN_OUTCOMES_CLEAN = frozenset({"test_skip_added", "test_file_deleted", "process_exit_added"})


def split(
    findings: list[str],
    where: list[dict[str, Any]],
    policy: str,
    test_outcomes: str | None = None,
    outcome_codes: Sequence[str] | None = None,
) -> tuple[list[str], list[dict[str, Any]]]:
    """(findings that block, warnings for the proposal). `findings`: the gates' codes; `where`: gates_step's located
    findings (code, path, lines), plus any other entries to show (verification.declared.places). Under any policy
    but approve_first nothing becomes a warning.

    `outcome_codes`: the per-test comparison's codes (outcomes.compare), or None when the run has none; they block
    like the gates' codes, except a declared removal. `test_outcomes`: the run's status for routing (None: the run
    predates these routes, so the text rules block as before)."""
    every = [*findings, *(outcome_codes or [])]
    if policy != "approve_first":
        return every, []
    warn = set(WARN_UNDER_APPROVE_FIRST) | {DECLARED_REMOVAL, NPM_REPORT_MISSING}
    if test_outcomes == CHECKED and outcome_codes is not None and not outcome_codes:
        warn |= WARN_WHEN_OUTCOMES_CLEAN
    blocking = [f for f in every if f not in warn]
    warned = {f for f in every if f in warn}
    shown = [w for w in where if w.get("code") in warned]
    # A warned code with no located entry (an old gates_step record) still shows its headline.
    missing = sorted(warned - {str(w.get("code")) for w in shown})
    notes = [w for w in where if w.get("code") in NOTES]
    return blocking, shown + [{"code": c, "path": "", "lines": []} for c in missing] + notes


def block_under_every_policy(findings: Sequence[str]) -> list[str]:
    """The gates' codes that block whatever the policy and the per-test check: no rule above turns them into a
    warning. Read before the policy step (workflows/edge_steps.py skips work for a run that goes to a person)."""
    warn = set(WARN_UNDER_APPROVE_FIRST) | set(WARN_WHEN_OUTCOMES_CLEAN) | {DECLARED_REMOVAL, NPM_REPORT_MISSING}
    return [f for f in findings if f not in warn]
