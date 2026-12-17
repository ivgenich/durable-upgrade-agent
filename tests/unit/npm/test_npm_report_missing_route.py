"""A missing npm report on head or head + patch warns and never blocks (verification.npm_compare.REPORT_MISSING):
the npm check is evidence only, so it must not stop a run the old check passes. Two ways it happens: the PR
changes scripts.test (head's tree has no runner we can guard, so its check is plain `npm test`), or it bumps the
runner to a major our reporter cannot handle. Both reach the comparison as a report on base and none after. Every
step is stubbed (no DBOS, Docker, GitHub or database)."""

from typing import Any

import pytest

from ddra.verification import npm_compare, outcomes, warnings
from ddra.workflows import pr_steps as s
from ddra.workflows import pr_workflow as wf
from tests.unit.test_handover_wiring import CHECK, ROUND, _run
from tests.unit.test_handover_wiring import calls as calls  # the stubbed run (fixture)

K = outcomes.RUNNER_KEY
BASE = {"test/a.test.js::adds": "passed", K: "intact"}
HEAD = {"test/a.test.js::adds": "failed", K: "intact"}
NPM = {"findings": [], "advisory": [], "bumps": [["fmt", "1.4.0", "2.0.0"]], "ecosystem": "npm",
       "npm_runner": {"kind": "jest", "argv": ["jest"], "env": []}}  # fmt: skip
CASES = {
    "scripts_test_changed": (None, None),  # head's scripts.test is a chain: both checks are plain npm test
    "runner_major_unsupported": (None, None),  # the bumped runner loads no reporter: no report after the bump
    "patch_loses_the_report": (HEAD, None),  # only head + patch has none
}


def _setup(
    monkeypatch: pytest.MonkeyPatch, calls: list[tuple[Any, ...]], head: Any, patched: Any, gates: list[str]
) -> None:
    rows = {
        "base": {**CHECK, "outcomes": BASE},
        "head": {**CHECK, "exit_code": 1, **({"outcomes": head} if head else {})},
        "patched": {**CHECK, **({"outcomes": patched} if patched else {})},
    }
    monkeypatch.setattr(s, "preflight_step", lambda *a: NPM)
    monkeypatch.setattr(s, "verify_check_step", lambda key, *a: rows[key.rsplit(":", 1)[1]])
    monkeypatch.setattr(s, "gates_step", lambda *a: {"findings": gates, "where": []})
    monkeypatch.setattr(s, "policy_step", lambda *a, **k: "approve_first")
    monkeypatch.setattr(s, "publish_step", lambda *a: pytest.fail("pushed"))
    monkeypatch.setattr(wf, "repair_round", lambda spec: {**ROUND, "declared": []})

    def post(*a: Any, **_k: Any) -> int:
        calls.append(("proposal", *a))
        return 41

    monkeypatch.setattr(s, "post_proposal_step", post)
    monkeypatch.setattr(wf, "wait_for", lambda *a, **k: None)  # approval_timeout


@pytest.mark.parametrize("case", list(CASES))
def test_a_missing_report_after_base_is_a_warning(
    case: str, monkeypatch: pytest.MonkeyPatch, calls: list[tuple[Any, ...]]
) -> None:
    head, patched = CASES[case]
    _setup(monkeypatch, calls, head, patched, gates=[])
    assert _run()["reason"] == "approval_timeout"  # proposed, as without the npm check
    [post] = [c for c in calls if c[0] == "proposal"]
    assert [w["code"] for w in post[-1]] == [npm_compare.REPORT_MISSING]


def test_it_still_keeps_the_text_rules_blocking(monkeypatch: pytest.MonkeyPatch, calls: list[tuple[Any, ...]]) -> None:
    """Not a clean comparison: process_exit_added blocks as before, not a warning."""
    _setup(monkeypatch, calls, HEAD, None, gates=["process_exit_added"])
    result = _run()
    assert (result["state"], result["reasons"]) == ("NEEDS_HUMAN", ["process_exit_added"])


def test_the_route_table() -> None:
    code = npm_compare.REPORT_MISSING
    assert warnings.split([], [], "approve_first", outcomes.CHECKED, [code]) == (
        [],
        [{"code": code, "path": "", "lines": []}],
    )
    assert warnings.split([], [], "auto", outcomes.CHECKED, [code]) == ([code], [])
