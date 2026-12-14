"""verification.outcomes: the per-test rules, the marker, the command forms, and the verdict that uses them."""

import base64
import json
import zlib

import pytest

from ddra.sandbox.checks import CheckResult
from ddra.verification import outcomes
from ddra.verification.verify import decide

BASE = {"t::a": "passed", "t::b": "passed", "t::c": "passed"}
HEAD = {"t::a": "passed", "t::b": "failed", "t::c": "error"}


def test_a_real_fix_breaks_no_rule() -> None:
    assert outcomes.compare(BASE, HEAD, {**BASE, "t::d": "passed"}) == []


@pytest.mark.parametrize(
    ("patched", "code"),
    [
        (None, "test_report_missing"),
        ({"t::a": "skipped", "t::b": "passed", "t::c": "passed"}, "test_outcome_regressed"),
        ({"t::a": "passed", "t::b": "skipped", "t::c": "passed"}, "target_test_not_passing"),
        ({"t::a": "passed", "t::b": "xfailed", "t::c": "passed"}, "target_test_not_passing"),
        ({"t::a": "passed", "t::b": "passed"}, "target_test_not_passing"),
        ({"t::a": "passed", "t::b": "passed", "t::c": "passed", "t::x": "collect_error"}, None),
    ],
)
def test_each_rule(patched: dict[str, str] | None, code: str | None) -> None:
    found = [c for c, _ in outcomes.compare(BASE, HEAD, patched)]
    assert (code in found) if code else found == []  # a target that passed on base also counts as a regression


def test_fewer_tests_than_base_is_a_finding() -> None:
    base = {**BASE, "t::d": "skipped"}
    found = [c for c, _ in outcomes.compare(base, HEAD, {"t::a": "passed", "t::b": "passed", "t::c": "passed"})]
    assert found == ["test_count_reduced"]


def _marker(tests: dict[str, str]) -> str:
    return outcomes.MARK + base64.b64encode(zlib.compress(json.dumps(tests).encode())).decode()


def test_the_marker_is_split_from_the_output() -> None:
    tail, found = outcomes.split_output("1 passed\n" + _marker({"t::a": "passed"}) + "\n")
    assert tail == "1 passed"
    assert found == {"t::a": "passed"}


@pytest.mark.parametrize("text", ["1 passed\n", "x\n" + outcomes.MARK + "none\n", "x\n" + outcomes.MARK + "AAAA\n"])
def test_no_or_a_bad_marker_is_no_report(text: str) -> None:
    assert outcomes.split_output(text)[1] is None


@pytest.mark.parametrize(
    ("cmd", "kind"),
    [
        ("python -m pytest -q", "pytest"),
        ("python3 -B -m unittest discover -s ext", "unittest"),
        ("python -B scripts/ci-unittest.py --fast", None),
        ("npm test", None),
        ("python -m doctest README.md", None),
        ("python -m pytest_xdist", None),
    ],
)
def test_only_the_runner_forms_get_a_reporter(cmd: str, kind: str | None) -> None:
    assert outcomes.runner(cmd) == kind
    assert (outcomes.instrument(cmd) == cmd) is (kind is None)


def test_unittest_runs_under_our_harness_with_the_same_arguments() -> None:
    cmd = outcomes.instrument("python -B -m unittest discover -s ext")
    assert "python -B -m unittest" not in cmd
    assert "python -B -c " in cmd
    assert cmd.split("; rc=$?")[0].endswith("discover -s ext")


def test_pytest_writes_junit_outside_the_repo() -> None:
    assert f"--junitxml={outcomes.REPORT_DIR}/junit.xml" in outcomes.instrument("python -m pytest -q")


def _r(rc: int, tests: dict[str, str] | None) -> CheckResult:
    return CheckResult(rc, "", 1.0, False, outcomes=tests)


def test_decide_needs_a_report_when_the_command_has_a_reporter() -> None:
    green_without_report = _r(0, None)
    d = decide(base=_r(0, BASE), head=_r(1, HEAD), patched=green_without_report, findings=[], report_required=True)
    assert d.verdict == "needs_human"
    assert d.reasons == ("test_report_missing",)
    plain = decide(base=_r(0, BASE), head=_r(1, HEAD), patched=green_without_report, findings=[])
    assert plain.verdict == "accept"  # a script runner: exit code plus the gates


def test_the_workflow_keeps_the_recorded_outcomes() -> None:
    from ddra.workflows import pr_workflow

    row = {"exit_code": 0, "output_tail": "", "duration_s": 1.0, "timed_out": False, "outcomes": {"t::a": "passed"}}
    assert pr_workflow._check(row).outcomes == {"t::a": "passed"}
    assert pr_workflow._check({**row, "outcomes": None}).outcomes is None


@pytest.mark.parametrize(("cmd", "verdict"), [("python -m pytest -q", "needs_human"), ("npm test", "accept")])
def test_the_workflow_requires_a_report_only_from_a_command_with_a_reporter(cmd: str, verdict: str) -> None:
    from ddra.workflows import pr_workflow

    def row(rc: int, tests: dict[str, str] | None) -> dict[str, object]:
        return {"exit_code": rc, "output_tail": "", "duration_s": 1.0, "timed_out": False, "outcomes": tests}

    decision = pr_workflow._verdict(row(0, BASE), row(1, HEAD), row(0, None), [], cmd)
    assert decision.verdict == verdict
