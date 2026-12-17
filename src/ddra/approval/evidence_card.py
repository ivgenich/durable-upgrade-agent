"""The verification evidence card: which checks ran outside the model for this repair, each with one state.

Built only from the run's recorded step outputs (the three test runs, the gates, the per-test comparison, the
release-notes edge inputs, the PR read before the proposal), so a replay builds the same card and no number in it is
typed by hand. Repair verification (did the patch fix the tests without weakening them) is kept apart from
publishing safety (may this patch be pushed). Publishing checks run after the proposal is posted, so on the proposal
they are NOT RUN.

No confidence figure: the benchmark is too small to calibrate one. The card describes executed checks; it is not a
probability that the patch is correct.

Every detail is our own text and numbers: repository text (test names, changed runner files) never goes in.
"""

import re
from collections.abc import Collection, Mapping, Sequence
from typing import Any, Literal

from ddra.verification.outcomes import CHECKED, INTACT, NO_BASE_REPORT, NOTICES, PASSED, RUNNER_KEY

State = Literal["PASSED", "FAILED", "NOT RUN", "INCONCLUSIVE"]
REPAIR = "repair"
PUBLISHING = "publishing"
_CODE = re.compile(r"[a-z0-9_:.-]{1,64}")
MAX_CODES = 8
AFTER_PROPOSAL = "runs after this comment, once someone replies"


def _row(group: str, check: str, state: State, detail: str) -> dict[str, str]:
    return {"group": group, "check": check, "state": state, "detail": detail}


def _ran(r: Mapping[str, Any]) -> str:
    return f"exit code {int(r['exit_code'])}, {float(r['duration_s']):.1f} s"


def _passed(r: Mapping[str, Any]) -> bool:
    return int(r["exit_code"]) == 0 and not r["timed_out"]


def _test_run(check: str, r: Mapping[str, Any], *, must_pass: bool) -> dict[str, str]:
    if r["timed_out"]:
        return _row(REPAIR, check, "INCONCLUSIVE", f"timed out after {float(r['duration_s']):.1f} s")
    if r.get("install_failed"):  # no test ran, so the exit code says nothing about the tests
        return _row(
            REPAIR, check, "INCONCLUSIVE", f"tests did not run: install failed (exit code {int(r['exit_code'])})"
        )
    ok = _passed(r) if must_pass else not _passed(r)
    return _row(REPAIR, check, "PASSED" if ok else "FAILED", _ran(r))


def _codes(codes: Sequence[str], warned: Collection[str]) -> str:
    """Our finding codes, at most MAX_CODES, each marked when the proposal shows it as a warning."""
    known = sorted({c for c in codes if _CODE.fullmatch(c)})
    shown = [f"`{c}`" + (" (warning above)" if c in warned else "") for c in known[:MAX_CODES]]
    more = len(known) - MAX_CODES
    return ", ".join(shown) + (f" and {more} more" if more > 0 else "")


def _tests(outcomes: object) -> tuple[int, int] | None:
    """(tests, passed) in a recorded per-test report, without the runner check's own entry."""
    if not isinstance(outcomes, dict):
        return None
    results = [str(v) for k, v in outcomes.items() if k != RUNNER_KEY]
    return len(results), sum(r == PASSED for r in results)


def _per_test(
    base: Mapping[str, Any],
    patched: Mapping[str, Any],
    status: str | None,
    codes: Sequence[str] | None,
    warned: Collection[str],
) -> dict[str, str]:
    check = "Each test's result compared on base, head and head + patch"
    if codes is None:
        return _row(REPAIR, check, "NOT RUN", NOTICES.get(status or "", "no per-test report for this test command"))
    if codes:
        return _row(REPAIR, check, "FAILED", _codes(codes, warned))
    if status == NO_BASE_REPORT or not isinstance(base.get("outcomes"), dict):
        # npm with no base report: npm_compare returns no code without comparing anything
        return _row(REPAIR, check, "NOT RUN", NOTICES[NO_BASE_REPORT])
    counts = [_tests(base.get("outcomes")), _tests(patched.get("outcomes"))]
    detail = (
        f"{counts[0][0]} tests on base ({counts[0][1]} passed), {counts[1][0]} on head + patch ({counts[1][1]} passed)"
        if counts[0] is not None and counts[1] is not None
        else "no rule broken"
    )
    if status != CHECKED:
        return _row(REPAIR, check, "INCONCLUSIVE", f"{detail}; {NOTICES.get(status or '', 'partial check')}")
    return _row(REPAIR, check, "PASSED", detail)


def _runner(base: Mapping[str, Any], patched: Mapping[str, Any]) -> dict[str, str]:
    check = "Test runner unchanged on head + patch"
    after = (patched.get("outcomes") or {}).get(RUNNER_KEY)
    if not isinstance(after, str):
        return _row(REPAIR, check, "NOT RUN", "no runner check for this test command")
    if after == INTACT:
        return _row(REPAIR, check, "PASSED", "the runner's entry points did not change")
    if after == (base.get("outcomes") or {}).get(RUNNER_KEY):  # outcomes.compare lets only this through
        return _row(REPAIR, check, "INCONCLUSIVE", "changed on base in the same way, so it is the repo's own setup")
    return _row(REPAIR, check, "FAILED", "the runner's entry points changed during the run")


def _gates(findings: Sequence[str], warned: Collection[str]) -> dict[str, str]:
    check = "Patch integrity, scope and risk rules"
    if not findings:
        return _row(REPAIR, check, "PASSED", "0 findings")
    return _row(REPAIR, check, "FAILED", f"{len(set(findings))} findings: {_codes(findings, warned)}")


_STATES: tuple[State, ...] = ("PASSED", "FAILED", "NOT RUN", "INCONCLUSIVE")
EDGE_CHECK = "Release-notes edge inputs on the old and the new version"
EDGE_CAVEAT = "the new version wrote these notes and ran them, so a PASS does not replace approval"


def _edge(edge: Mapping[str, Any] | None, other_bumps: int) -> dict[str, str]:
    """The release-notes gate's row, from edge_inputs_step's recorded output. Counts and our own reason text only:
    no call from the notes goes in. An unknown state shows INCONCLUSIVE. `other_bumps`: bumped packages in the PR
    besides the one the run repaired; the gate does not check them, and the row says so."""
    others = f"; {other_bumps} other bumped packages in this PR not checked" if other_bumps > 0 else ""
    if edge is None:
        return _row(REPAIR, EDGE_CHECK, "NOT RUN", "not run for this run" + others)
    state: State = next((s for s in _STATES if s == edge.get("state")), "INCONCLUSIVE")
    reason = " ".join(str(edge.get("reason", "")).split())[:200]
    cases = edge.get("cases") or []
    if state == "NOT RUN" or not cases:
        return _row(REPAIR, EDGE_CHECK, state, (reason or "no reason recorded") + others)
    found = [str(c.get("classification")) for c in cases]
    counts = ", ".join(f"{found.count(k)} {k}" for k in ("FAIL", "INCONCLUSIVE", "PASS") if k in found)
    return _row(REPAIR, EDGE_CHECK, state, f"{len(found)} inputs: {counts}{others}; {EDGE_CAVEAT}")


def build(
    *,
    base: Mapping[str, Any],
    head: Mapping[str, Any],
    patched: Mapping[str, Any],
    gate_findings: Sequence[str],
    outcome_status: str | None,
    outcome_codes: Sequence[str] | None,
    warned: Collection[str],
    pr_head: str,
    edge: Mapping[str, Any] | None = None,
    other_bumps: int = 0,
) -> list[dict[str, str]]:
    """The card's rows, in order. `base`, `head`, `patched`: verify_check_step outputs. `gate_findings`:
    gates_step's codes. `outcome_status`: the run's per-test status (verification.outcomes, after the base run);
    `outcome_codes`: the per-test comparison's codes, None when it did not run. `warned`: the codes the proposal
    shows as warnings. `pr_head`: the head pr_head_step read before the proposal. The workflow posts no proposal
    when that read finds the PR closed or its head moved, so on a proposal this row is always PASSED. `edge`:
    edge_inputs_step's output (the release-notes gate), None when the run has none; `other_bumps`: bumped packages
    in the PR the gate did not check."""
    return [
        _test_run("Tests pass on the base branch", base, must_pass=True),
        _test_run("Tests fail on the PR head (something to fix)", head, must_pass=False),
        _test_run("Tests pass on the PR head with the patch", patched, must_pass=True),
        _per_test(base, patched, outcome_status, outcome_codes, warned),
        _runner(base, patched),
        _gates(gate_findings, warned),
        _edge(edge, other_bumps),
        _row(
            PUBLISHING,
            "PR open and its head unchanged since the run started",
            "PASSED",
            f"head `{pr_head[:12]}`, read again before this comment"
            if re.fullmatch(r"[0-9a-f]{7,64}", pr_head)
            else "head not a commit id",
        ),
        _row(PUBLISHING, "Approval names this patch hash", "NOT RUN", AFTER_PROPOSAL),
        _row(PUBLISHING, "Approver has write access", "NOT RUN", AFTER_PROPOSAL),
        _row(PUBLISHING, "Approval and PR head read again right before the push", "NOT RUN", AFTER_PROPOSAL),
    ]
