"""Compare three npm reports (base, head, head + patch): outcomes.compare on the tests, plus one rule for the
entries the runner made (npm_report.RUNNER_MADE: a failing hook or suite, a file that throws at import).

Those entries are not tests: once fixed they are gone, not passed (mocha drops a hook that no longer fails, a file
that loads has no file-level entry). So outcomes.compare, which needs every failing id on head to pass on head +
patch, never sees them. Two rules take its place:
- a runner-made id failing on head (error or collect_error) must be absent from head + patch or not failing there
  (target_test_not_passing);
- a runner-made id failing on head + patch must be failing on base too (test_outcome_regressed, added to that
  finding's detail): a patch that moves a check into an afterAll that throws, or breaks a hook, gives the runner an
  error the base did not have. The tests under a broken hook are also reported as errors by the reporters.

A base run with no report of ours gives no findings: our reporter does not work for this repo, so the run falls
back to the old check (the exit code plus the source checks), and outcomes.after_base gives it the status
NO_BASE_REPORT. The base tree is not the agent's to change.

A missing report on head or head + patch, with one on base, is REPORT_MISSING: a warning for the approver under
approve_first (verification.warnings), never a block. The PR may change scripts.test or bump the runner to a
major our reporter cannot handle, and the check is evidence only: it must not stop a run the old check passes. It
still counts as a finding, so the text rules that warn only next to a clean comparison keep blocking.

outcomes.compare itself is unchanged, so the Python check is unchanged.
"""

from collections.abc import Mapping

from ddra.verification import outcomes
from ddra.verification.npm_report import runner_made
from ddra.verification.outcomes import COLLECT_ERROR, ERROR, FAILED

FAILING = frozenset({FAILED, ERROR, COLLECT_ERROR})
REPORT_MISSING = "npm_report_missing"


def compare(
    base: dict[str, str] | None,
    head: dict[str, str] | None,
    patched: dict[str, str] | None,
    declared: Mapping[str, str] | None = None,
) -> list[tuple[str, str]]:
    """(reason, detail) for each rule the three reports break; empty when the outcomes support the exit codes.
    `declared`: as outcomes.compare (a runner-made id is never declarable: verification.declared.resolve)."""
    if base is None:  # our reporter gives no report for this repo: the old check applies
        return []
    if head is None or patched is None:
        missing = [n for n, r in (("head", head), ("head + patch", patched)) if r is None]
        return [(REPORT_MISSING, f"no test report of ours for {', '.join(missing)}; base had one")]
    problems = outcomes.compare(_tests(base), _tests(head), _tests(patched), declared)
    still = sorted(t for t, o in head.items() if runner_made(t) and o in FAILING and patched.get(t) in FAILING)
    if still:
        detail = f"runner error on head, still failing on head + patch: {_names(still)}"
        problems = _add(problems, "target_test_not_passing", detail)
    new = sorted(t for t, o in patched.items() if runner_made(t) and o in FAILING and base.get(t) not in FAILING)
    if new:
        problems = _add(problems, "test_outcome_regressed", f"runner error on head + patch, not on base: {_names(new)}")
    return problems


def _add(problems: list[tuple[str, str]], reason: str, detail: str) -> list[tuple[str, str]]:
    """`problems` with `detail` joined to the finding `reason` (one finding per reason, as outcomes.compare gives)."""
    if any(r == reason for r, _ in problems):
        return [(r, f"{d}; {detail}" if r == reason else d) for r, d in problems]
    return [*problems, (reason, detail)]


def _names(ids: list[str]) -> str:
    return ", ".join(ids[:5]) + (f" and {len(ids) - 5} more" if len(ids) > 5 else "")


def _tests(report: dict[str, str]) -> dict[str, str]:
    return {t: o for t, o in report.items() if not runner_made(t)}
