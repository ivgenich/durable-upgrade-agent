"""verification.outcomes: the per-test rules, the marker, the command forms, and the verdict that uses them."""

import base64
import json
import zlib
from pathlib import Path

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


def _ours(line: str) -> str:
    return f"\n{line}\n{outcomes.END}\n"  # what summary_command() prints after the tail


def test_the_marker_is_split_from_the_output() -> None:
    tail, found = outcomes.split_output("1 passed\n" + _ours(_marker({"t::a": "passed"})))
    assert tail == "1 passed"
    assert found == {"t::a": "passed"}


FORGED = _marker({"t::a": "passed"})


@pytest.mark.parametrize(
    "text",
    [
        "1 passed\n",
        "x\n" + _ours(outcomes.MARK + "none"),
        "x\n" + _ours(outcomes.MARK + "AAAA"),
        "x\n" + FORGED + "\n",  # a marker with no END of ours after it
        "x\n" + FORGED + "\nKilled\n",  # a marker, then the output ends without our END (the script was cut off)
        "x\n" + FORGED + "\n" + outcomes.END + "\n" + _ours(""),  # the tests printed a marker and an END; ours is empty
        "x\n" + FORGED + "\n" + _ours(outcomes.MARK + "none"),  # the tests printed a marker; our summary says none
    ],
)
def test_no_or_a_bad_marker_is_no_report(text: str) -> None:
    assert outcomes.split_output(text)[1] is None


def test_the_check_script_prints_our_summary_last() -> None:
    command = outcomes.summary_command()
    assert command.endswith(f"echo {outcomes.END}")
    assert f"head -c {outcomes.MAX_MARK_BYTES}" in command


def test_the_harness_writes_no_report_over_anything_already_there(tmp_path: Path) -> None:
    import subprocess
    import sys

    (tmp_path / "test_one.py").write_text(
        "import unittest\n\nclass T(unittest.TestCase):\n    def test_ok(self):\n        pass\n"
    )
    report = tmp_path / "report"
    harness = outcomes.UNITTEST_HARNESS.replace(outcomes.REPORT_DIR, str(report))
    summary = outcomes.SUMMARY.replace(outcomes.REPORT_DIR, str(report))

    codes: list[int] = []

    def run() -> dict[str, str] | None:
        argv = [sys.executable, "-c", harness, "discover", "-s", "."]
        codes.append(subprocess.run(argv, cwd=tmp_path, capture_output=True, timeout=60).returncode)
        done = subprocess.run([sys.executable, "-I", "-S", "-c", summary], capture_output=True, text=True, timeout=60)
        return outcomes.split_output(done.stdout + outcomes.END + "\n")[1]

    assert run() == {"test_one.T.test_ok": "passed"}
    assert codes[-1] == 0
    (report / "unittest.json").write_text('{"tests": {"test_one.T.test_forged": "passed"}}')  # a planted report
    run()
    assert codes[-1] != 0  # the harness refuses to run over it: the run is red whatever the report says
    (report / "unittest.json").unlink()
    (report / "unittest.json").mkdir()  # something at the report path before the run: a directory
    assert run() is None
    (report / "unittest.json").rmdir()
    (tmp_path / "elsewhere.json").write_text('{"tests": {"test_one.T.test_forged": "passed"}}')
    (report / "unittest.json").symlink_to(tmp_path / "elsewhere.json")  # or a link to a forged report
    assert run() is None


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


@pytest.mark.parametrize(
    ("cmd", "ecosystem", "status"),
    [
        ("python -m pytest -q", "pip", "per_test"),
        ("python -B -m unittest discover -s ext", "uv", "per_test"),
        ("python -B scripts/ci-unittest.py", "pip", "not_available_script_runner"),
        ("npm test", "npm", None),
    ],
)
def test_the_run_records_whether_each_test_was_checked(cmd: str, ecosystem: str, status: str | None) -> None:
    assert outcomes.status(cmd, ecosystem) == status


def test_the_proposal_carries_the_notice_as_our_own_text() -> None:
    from ddra.approval import proposal

    body = proposal.render("r1", "a" * 64, "--- a\n+++ b\n", summary="x", notice=outcomes.SCRIPT_RUNNER_NOTICE)
    assert f"**Note:** {outcomes.SCRIPT_RUNNER_NOTICE}" in body
    assert body.index(outcomes.SCRIPT_RUNNER_NOTICE) < body.index("#### Patch")
    assert "**Note:**" not in proposal.render("r1", "a" * 64, "--- a\n+++ b\n", summary="x")


def test_the_summariser_reads_a_real_pytest_junit_with_skips_and_xfails(tmp_path: Path) -> None:
    """pytest writes the junit (our own dev pytest, a throwaway test file); SUMMARY reads it as in the sandbox."""
    import subprocess
    import sys

    (tmp_path / "test_kinds.py").write_text(
        "import pytest\n\n"
        "def test_ok():\n    assert True\n\n"
        "def test_bad():\n    assert False\n\n"
        "@pytest.mark.skip(reason='x')\ndef test_skipped():\n    pass\n\n"
        "@pytest.mark.xfail(reason='x')\ndef test_xfail():\n    assert False\n\n"
        "def test_inline_skip():\n    pytest.skip('x')\n"
    )
    report = tmp_path / "report"
    report.mkdir()
    pytest_argv = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", f"--junitxml={report}/junit.xml"]
    subprocess.run([*pytest_argv, "test_kinds.py"], cwd=tmp_path, capture_output=True, check=False, timeout=120)
    summary = outcomes.SUMMARY.replace(outcomes.REPORT_DIR, str(report))
    done = subprocess.run([sys.executable, "-I", "-S", "-c", summary], capture_output=True, text=True, timeout=60)
    found = outcomes.split_output(done.stdout + outcomes.END + "\n")[1]
    assert found == {
        "test_kinds::test_ok": "passed",
        "test_kinds::test_bad": "failed",
        "test_kinds::test_skipped": "skipped",
        "test_kinds::test_xfail": "xfailed",
        "test_kinds::test_inline_skip": "skipped",
    }
