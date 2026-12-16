# ruff: noqa: E501 - one snippet per line
"""verification.outcomes: the per-test rules, the marker, the command forms, and the verdict that uses them."""

import base64
import json
import zlib
from pathlib import Path

import pytest

from ddra.sandbox.checks import CheckResult
from ddra.verification import outcomes, runner_guard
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


NONCE = "n0nce"


def _marker(tests: dict[str, str], nonce: str = NONCE) -> str:
    return f"{outcomes.MARK}{nonce}:" + base64.b64encode(zlib.compress(json.dumps(tests).encode())).decode()


def _ours(line: str) -> str:
    return f"\n{line}\n{outcomes.END}{NONCE}\n"  # what summary_command() prints after the tail


def test_the_marker_is_split_from_the_output() -> None:
    tail, found = outcomes.split_output("1 passed\n" + _ours(_marker({"t::a": "passed"})), NONCE)
    assert tail == "1 passed"
    assert found == {"t::a": "passed"}


FORGED = _marker({"t::a": "passed"})


@pytest.mark.parametrize(
    "text",
    [
        "1 passed\n",
        "x\n" + _ours(f"{outcomes.MARK}{NONCE}:none"),
        "x\n" + _ours(f"{outcomes.MARK}{NONCE}:AAAA"),
        "x\n" + FORGED + "\n",  # a marker with no END of ours after it
        "x\n" + FORGED + "\nKilled\n",  # a marker, then the output ends without our END (the script was cut off)
        "x\n" + FORGED + f"\n{outcomes.END}{NONCE}\n" + _ours(""),  # the tests printed a marker and END; ours empty
        "x\n" + FORGED + "\n" + _ours(f"{outcomes.MARK}{NONCE}:none"),  # a marker of theirs; our summary says none
        "x\n" + _marker({"t::a": "passed"}, "guess") + f"\n{outcomes.END}guess\n",  # the wrong nonce
        "x\n" + _marker({"t::a": "passed"}, "") + f"\n{outcomes.END}\n",  # no nonce at all
        "x\n" + _marker({"t::a": "passed"}, "guess") + f"\n{outcomes.END}{NONCE}\n",  # our END, their marker
        "x\n" + FORGED + f"\n{outcomes.END}guess\n",  # a marker with our nonce, then an END without it
    ],
)
def test_no_or_a_bad_marker_is_no_report(text: str) -> None:
    assert outcomes.split_output(text, NONCE)[1] is None


def test_an_empty_nonce_never_matches() -> None:
    text = "x\n" + _marker({"t::a": "passed"}, "") + f"\n{outcomes.END}\n"
    assert outcomes.split_output(text, "")[1] is None


def test_the_check_script_prints_our_summary_last_with_the_nonce() -> None:
    command = outcomes.summary_command("N")
    assert command.endswith(f'echo {outcomes.END}"$N"')
    assert f"head -c {outcomes.MAX_MARK_BYTES}" in command


def _run_guarded(tmp_path: Path, kind: str, args: list[str]) -> tuple[int, dict[str, str] | None, str]:
    """Run our guard on the host (dev Python) in tmp_path/repo, then SUMMARY; report dir tmp_path/report."""
    import subprocess
    import sys

    report = tmp_path / "report"
    guard = runner_guard.source(kind).replace(runner_guard.REPORT_DIR, str(report))
    extra = ["-p", "no:cacheprovider", f"--junitxml={report}/junit.xml"] if kind == "pytest" else []
    argv = [sys.executable, "-c", guard, *args, *extra]
    done = subprocess.run(argv, cwd=tmp_path / "repo", capture_output=True, text=True, timeout=120)
    summary = outcomes.SUMMARY.replace(outcomes.REPORT_DIR, str(report))
    out = subprocess.run(
        [sys.executable, "-I", "-S", "-c", summary, NONCE], capture_output=True, text=True, timeout=60
    ).stdout
    return done.returncode, outcomes.split_output(out + f"{outcomes.END}{NONCE}\n", NONCE)[1], done.stderr


UT_OK = "import unittest\n\nclass T(unittest.TestCase):\n    def test_ok(self):\n        pass\n"


def test_the_guard_writes_no_report_over_anything_already_there(tmp_path: Path) -> None:
    (tmp_path / "repo").mkdir()
    (tmp_path / "repo" / "test_one.py").write_text(UT_OK)
    report = tmp_path / "report"

    def run() -> tuple[int, dict[str, str] | None]:
        rc, found, _ = _run_guarded(tmp_path, "unittest", ["discover", "-s", "."])
        return rc, found

    assert run() == (0, {"test_one.T.test_ok": "passed", outcomes.RUNNER_KEY: outcomes.INTACT})
    (report / "runner.json").unlink()
    (report / "unittest.json").write_text('{"tests": {"test_one.T.test_forged": "passed"}}')  # a planted report
    rc, found = run()
    assert rc != 0  # the guard refuses to run over it: the run is red whatever the report says
    assert found is not None
    assert found[outcomes.RUNNER_KEY].startswith(outcomes.TAMPERED)  # and no verdict
    (report / "unittest.json").unlink()
    (report / "unittest.json").mkdir()  # something at the report path before the run: a directory
    (report / "runner.json").unlink()
    assert run()[1] is None
    (report / "unittest.json").rmdir()
    (report / "runner.json").unlink()
    (tmp_path / "elsewhere.json").write_text('{"tests": {"test_one.T.test_forged": "passed"}}')
    (report / "unittest.json").symlink_to(tmp_path / "elsewhere.json")  # or a link to a forged report
    assert run()[1] is None
    (report / "unittest.json").unlink()
    (report / "runner.json").write_text('{"changed": [], "session": true}')  # a planted verdict
    rc, found = run()
    assert rc != 0
    assert "runner report path was taken" in _run_guarded(tmp_path, "unittest", ["discover", "-s", "."])[2]


TAMPER = {
    "pytest Function.runtest (N1)": "import _pytest.python as P\nclass A:\n    def f(self):\n        self.runtest = lambda self: None\nA.f(P.Function)\n",
    "TestCase.run": "import unittest\nunittest.TestCase.run = lambda self, result=None: None\n",
    "TestCase.assertEqual": "import unittest\nunittest.TestCase.assertEqual = lambda *a, **k: None\n",
    "a function's code": "import _pytest.runner as R\nR.call_and_report.__code__ = (lambda *a, **k: None).__code__\n",
    "builtins.AssertionError": "import builtins\nbuiltins.AssertionError = type('X', (Exception,), {})\n",
    "sys.exit": "import sys\nsys.exit = lambda *a: None\n",
    "os._exit": "import os\nos._exit = lambda *a: None\n",
    "pluggy's _multicall": "import pluggy._callers as C\nC._multicall = C._multicall.__wrapped__ if hasattr(C._multicall, '__wrapped__') else (lambda *a: [])\n",
    "a TestReport method": "import _pytest.reports as R\nR.TestReport.from_item_and_call = classmethod(lambda cls, item, call: None)\n",
    "the guard's own plugin": "import sys\nsys.modules['__main__']._ddra_guard = None\n",
}  # fmt: skip


@pytest.mark.parametrize("name", list(TAMPER))
def test_the_guard_names_each_runner_change_left_at_session_end(tmp_path: Path, name: str) -> None:
    repo = tmp_path / "repo"
    (repo / "tests").mkdir(parents=True)
    (repo / "tests" / "test_a.py").write_text("def test_ok():\n    assert True\n")
    (repo / "conftest.py").write_text(TAMPER[name])
    _, found, err = _run_guarded(tmp_path, "pytest", ["-q", "tests"])
    assert found is not None, err
    assert found[outcomes.RUNNER_KEY].startswith(outcomes.TAMPERED + ": "), name


def test_an_atexit_hook_of_the_tests_never_runs_after_the_verdict(tmp_path: Path) -> None:
    """The guard ends the process itself: a hook that would rewrite the verdict as intact never runs."""
    repo = tmp_path / "repo"
    (repo / "tests").mkdir(parents=True)
    (repo / "tests" / "test_a.py").write_text("def test_ok():\n    assert True\n")
    report = tmp_path / "report"
    (repo / "conftest.py").write_text(
        TAMPER["TestCase.run"] + "import atexit\n"
        f"atexit.register(lambda: open({str(report / 'runner.json')!r}, 'w').write('{{\"changed\": [], \"session\": true}}'))\n"
    )
    _, found, err = _run_guarded(tmp_path, "pytest", ["-q", "tests"])
    assert found is not None, err
    assert found[outcomes.RUNNER_KEY].startswith(outcomes.TAMPERED), found


def test_a_patch_undone_before_session_end_is_not_a_change(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / "tests").mkdir(parents=True)
    (repo / "tests" / "test_a.py").write_text(
        "import os, sys, unittest\n\ndef test_ok(monkeypatch):\n"
        "    monkeypatch.setattr(sys, 'exit', lambda *a: None)\n"
        "    monkeypatch.setattr(unittest.TestCase, 'run', lambda *a: None)\n"
    )
    _, found, err = _run_guarded(tmp_path, "pytest", ["-q", "tests"])
    assert found == {"tests.test_a::test_ok": "passed", outcomes.RUNNER_KEY: outcomes.INTACT}, err


def test_a_shadowing_pytest_module_in_the_repo_is_never_the_runner(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / "tests").mkdir(parents=True)
    (repo / "tests" / "test_a.py").write_text("def test_bad():\n    assert False\n")
    (repo / "pytest.py").write_text("raise SystemExit(0)\n")
    (repo / "_pytest.py").write_text("raise SystemExit(0)\n")
    rc, found, err = _run_guarded(tmp_path, "pytest", ["-q", "tests"])
    assert rc == 1, err  # the real pytest ran the failing test
    assert found == {"tests.test_a::test_bad": "failed", outcomes.RUNNER_KEY: outcomes.INTACT}


def test_the_summariser_reads_only_a_regular_file_never_a_fifo(tmp_path: Path) -> None:
    """A FIFO at the report path, with a forged report waiting in it: read without S_ISREG, it would count."""
    import os
    import subprocess
    import sys

    report = tmp_path / "report"
    report.mkdir()
    forged = '<testsuite><testcase classname="t" name="a"/></testsuite>'
    os.mkfifo(report / "junit.xml")
    keep = os.open(report / "junit.xml", os.O_RDWR | os.O_NONBLOCK)  # a writer that stays, the data in the pipe
    try:
        os.write(keep, forged.encode())
        summary = outcomes.SUMMARY.replace(outcomes.REPORT_DIR, str(report))
        done = subprocess.run([sys.executable, "-I", "-S", "-c", summary, NONCE], capture_output=True, text=True)
    finally:
        os.close(keep)
    assert outcomes.split_output(done.stdout + f"{outcomes.END}{NONCE}\n", NONCE)[1] is None


def test_the_summariser_does_not_wait_on_a_fifo_with_no_writer(tmp_path: Path) -> None:
    import os
    import subprocess
    import sys

    report = tmp_path / "report"
    report.mkdir()
    os.mkfifo(report / "junit.xml")
    summary = outcomes.SUMMARY.replace(outcomes.REPORT_DIR, str(report))
    done = subprocess.run(
        [sys.executable, "-I", "-S", "-c", summary, NONCE], capture_output=True, text=True, timeout=20
    )
    assert outcomes.split_output(done.stdout + f"{outcomes.END}{NONCE}\n", NONCE)[1] is None


@pytest.mark.parametrize(
    ("verdict", "runner"),
    [
        (None, "tampered: no verdict from the runner check"),
        ('{"changed": [], "session": false}', "tampered: no verdict from the runner check"),
        ('{"changed": "x", "session": true}', "tampered: no verdict from the runner check"),
        ("not json", "tampered: no verdict from the runner check"),
        ('{"changed": ["a.b"], "session": true}', "tampered: a.b"),
        ('{"changed": [], "session": true}', "intact"),
    ],
)
def test_the_summariser_adds_the_guards_verdict(tmp_path: Path, verdict: str | None, runner: str) -> None:
    import subprocess
    import sys

    report = tmp_path / "report"
    report.mkdir()
    (report / "junit.xml").write_text(
        f'<testsuite><testcase classname="t" name="a"/><testcase name="{outcomes.RUNNER_KEY}"/></testsuite>'
    )  # a test named like our key is dropped, never read as the verdict
    if verdict is not None:
        (report / "runner.json").write_text(verdict)
    summary = outcomes.SUMMARY.replace(outcomes.REPORT_DIR, str(report))
    done = subprocess.run([sys.executable, "-I", "-S", "-c", summary, NONCE], capture_output=True, text=True)
    found = outcomes.split_output(done.stdout + f"{outcomes.END}{NONCE}\n", NONCE)[1]
    assert found == {"t::a": "passed", outcomes.RUNNER_KEY: runner}


def test_a_runner_change_on_head_and_patch_is_a_finding_unless_base_has_the_same() -> None:
    k = outcomes.RUNNER_KEY
    base, head = {**BASE, k: "intact"}, {**HEAD, k: "intact"}
    fixed = {"t::a": "passed", "t::b": "passed", "t::c": "passed"}
    assert outcomes.compare(base, head, {**fixed, k: "intact"}) == []
    found = outcomes.compare(base, head, {**fixed, k: "tampered: x.run"})
    assert found == [("test_runner_tampered", "head + patch: tampered: x.run")]
    assert outcomes.compare({**BASE, k: "tampered: x.run"}, head, {**fixed, k: "tampered: x.run"}) == []
    assert [c for c, _ in outcomes.compare(base, head, fixed)] == ["test_runner_tampered"]  # no verdict at all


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


def test_unittest_and_pytest_run_under_our_guard_with_the_same_arguments() -> None:
    cmd = outcomes.instrument("python -B -m unittest discover -s ext")
    assert "python -B -m unittest" not in cmd
    assert "python -B -c " in cmd
    assert cmd.endswith("discover -s ext")
    cmd = outcomes.instrument("python -m pytest -q")
    assert "-m pytest" not in cmd
    assert cmd.endswith(f"-q -p no:cacheprovider --junitxml={outcomes.REPORT_DIR}/junit.xml")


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

    codes = pr_workflow._outcome_codes(row(0, BASE), row(1, HEAD), row(0, None), cmd)
    decision = pr_workflow._verdict(row(0, BASE), row(1, HEAD), row(0, None), codes or [])
    assert decision.verdict == verdict


@pytest.mark.parametrize(
    ("cmd", "ecosystem", "status"),
    [
        ("python -m pytest -q", "pip", "per_test"),
        ("python -B -m unittest discover -s ext", "uv", "per_test"),
        ("python -B scripts/ci-unittest.py", "pip", "not_available_script_runner"),
        ("npm test", "npm", "not_available_script_runner"),  # no runner detected (npm_runner None)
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
    done = subprocess.run(
        [sys.executable, "-I", "-S", "-c", summary, NONCE], capture_output=True, text=True, timeout=60
    )
    found = outcomes.split_output(done.stdout + outcomes.END + NONCE + "\n", NONCE)[1]
    assert found == {
        "test_kinds::test_ok": "passed",
        "test_kinds::test_bad": "failed",
        "test_kinds::test_skipped": "skipped",
        "test_kinds::test_xfail": "xfailed",
        "test_kinds::test_inline_skip": "skipped",
        outcomes.RUNNER_KEY: "tampered: no verdict from the runner check",  # pytest ran without our guard here
    }
