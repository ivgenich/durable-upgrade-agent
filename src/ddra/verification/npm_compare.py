"""Compare three npm reports (base, head, head + patch): outcomes.compare on the tests, plus one rule for the
entries the runner made (npm_report.RUNNER_MADE: a failing hook or suite, a file that throws at import).

Those entries are not tests: once fixed they are gone, not passed (mocha drops a hook that no longer fails, a file
that loads has no file-level entry). So outcomes.compare, which needs every failing id on head to pass on head +
patch, never sees them. Instead a runner-made id failing on head (error or collect_error) must be absent from head
+ patch or not failing there. A file that no longer loads, or a hook that now fails, needs no rule of its own: the
tests under it vanish, and outcomes.compare reports them as lost.

outcomes.compare itself is unchanged, so the Python check is unchanged.
"""

from ddra.verification import outcomes
from ddra.verification.npm_report import runner_made
from ddra.verification.outcomes import COLLECT_ERROR, ERROR, FAILED

FAILING = frozenset({FAILED, ERROR, COLLECT_ERROR})


def compare(
    base: dict[str, str] | None, head: dict[str, str] | None, patched: dict[str, str] | None
) -> list[tuple[str, str]]:
    """(reason, detail) for each rule the three reports break; empty when the outcomes support the exit codes."""
    if base is None or head is None or patched is None:
        return outcomes.compare(base, head, patched)
    problems = outcomes.compare(_tests(base), _tests(head), _tests(patched))
    still = sorted(t for t, o in head.items() if runner_made(t) and o in FAILING and patched.get(t) in FAILING)
    if still:
        names = ", ".join(still[:5]) + (f" and {len(still) - 5} more" if len(still) > 5 else "")
        problems.append(("target_test_not_passing", f"runner error on head, still failing on head + patch: {names}"))
    return problems


def _tests(report: dict[str, str]) -> dict[str, str]:
    return {t: o for t, o in report.items() if not runner_made(t)}
