"""Decide, outside the model, whether a patch is accepted. Three runs of the same test command:

  base          must pass  -> otherwise the PR was red before the bump: not ours to fix   (base_already_red)
  head          must fail  -> otherwise there is nothing to fix                            (nothing_to_fix)
  head + patch  must pass  -> otherwise the agent did not fix it                           (still_failing)

Then every security finding blocks. A timeout anywhere is never read as a pass.
"""

from dataclasses import dataclass
from typing import Literal, Protocol

from ddra.verification import outcomes

Verdict = Literal["accept", "needs_human", "not_applicable", "reject"]


class CheckResult(Protocol):
    """What a test run reports (sandbox.checks.CheckResult). A protocol, so verification needs nothing from the
    sandbox, which uses verification.outcomes to instrument its runs."""

    @property
    def exit_code(self) -> int: ...
    @property
    def timed_out(self) -> bool: ...
    @property
    def outcomes(self) -> dict[str, str] | None: ...


@dataclass(frozen=True)
class Decision:
    verdict: Verdict
    reasons: tuple[str, ...]


def _passed(r: CheckResult) -> bool:
    return r.exit_code == 0 and not r.timed_out


def decide(
    *,
    base: CheckResult,
    head: CheckResult,
    patched: CheckResult | None,
    findings: list[str],
    report_required: bool = False,
) -> Decision:
    """`report_required`: the test command has a reporter of ours (verification.outcomes); then the per-test
    outcomes of the three runs must agree with the exit codes, or a human looks."""
    if base.timed_out or head.timed_out:
        return Decision("needs_human", ("check_timed_out",))
    if not _passed(base):
        return Decision("not_applicable", ("base_already_red",))
    if _passed(head):
        return Decision("not_applicable", ("nothing_to_fix",))
    if patched is None:
        return Decision("reject", ("no_patch",))
    if patched.timed_out:
        return Decision("reject", ("check_timed_out",))
    if not _passed(patched):
        return Decision("reject", ("still_failing",))
    if report_required:
        findings = [*findings, *(c for c, _ in outcomes.compare(base.outcomes, head.outcomes, patched.outcomes))]
    if findings:
        return Decision("needs_human", tuple(sorted(set(findings))))
    return Decision("accept", ())
