"""Per-test outcomes, so the verdict does not rest on the exit code alone (Python, `-m pytest` / `-m unittest`).

The exit code is the one number repository code controls most easily: `os._exit(0)`, a replaced `TestCase.run`, a
shadowed module. Here each test's outcome is recorded by a reporter that is not repository code, inside a test
process our guard starts (verification.runner_guard):

  pytest      `--junitxml` to /tmp/ddra-report (pytest's own reporter, `-p no:cacheprovider`)
  unittest    the guard runs the same TestProgram with a result class of ours that writes each test's outcome
  a script    (`python scripts/ci-unittest.py`): no report; the verdict falls back to the exit code plus the gates

The guard also says whether the runner's entry points were changed by session end (`test_runner_tampered`).

After the tests the check script kills every process the sandbox user still has (the tests' leftovers), then
SUMMARY (stdlib only, `python3 -I -S`, started by our script, not by the tests) reads the reports and prints one
marker line carrying the run's nonce; the script then prints our END line with the nonce. Only stdout is read, and
only its last END line with the right nonce and the marker right before it count. The verdict then requires, on
base, head and head + patch: a well-formed report (a process that ends itself early leaves none, so this fails
closed); the runner intact on head + patch (unless base has the same change); every test that passed on base
passes on head + patch; every test that failed on head passes on head + patch, not skipped and not xfail; and no
fewer tests than base.

What this does NOT stop: code in the test process runs as the same user as the check script. It can write a
forged report before the summariser runs, read the nonce (it is in /proc/1/environ, which the same user can
read), and attack the guard itself. Killing leftovers and the nonce raise the bar; they are heuristics like the
gates, and the human approving the diff is the control. See docs/THREAT_MODEL.md.
"""

import base64
import json
import shlex
import zlib
from collections.abc import Mapping
from typing import Literal

from ddra.verification import npm_outcomes, runner_guard
from ddra.verification.declared import removed as removed_declared
from ddra.verification.npm_outcomes import Runner as NpmRunner

REPORT_DIR = runner_guard.REPORT_DIR
MARK = "DDRA-OUTCOMES:"
END = "DDRA-OUTCOMES-END:"  # printed by the check script itself, after the summariser, then the nonce
RUNNER_KEY = "ddra:runner"  # in the outcomes dict: the guard's verdict (SUMMARY sets it over any test of that name)
INTACT = "intact"
TAMPERED = "tampered"
MAX_MARK_BYTES = 400_000
Runner = Literal["pytest", "unittest"]
PASSED, FAILED, ERROR, SKIPPED, XFAILED, XPASSED, COLLECT_ERROR = (
    "passed",
    "failed",
    "error",
    "skipped",
    "xfailed",
    "xpassed",
    "collect_error",
)

SUMMARY = r"""
import base64, json, os, sys, zlib
import stat
import xml.etree.ElementTree as ET
D, NONCE = "@DIR@", sys.argv[1] if len(sys.argv) > 1 else ""
def regular(path):
    # A regular file, opened without following a link and without waiting on a FIFO; anything else is no report.
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    with os.fdopen(fd, "rb") as f:
        return f.read() if stat.S_ISREG(os.fstat(f.fileno()).st_mode) else None
def runner_verdict():
    # The guard's verdict (verification.runner_guard): intact only if it reached session end and saw no change.
    try:
        v = json.loads(regular(D + "/runner.json") or b"null")
    except Exception:
        v = None
    if not isinstance(v, dict) or not isinstance(v.get("changed"), list) or v.get("session") is not True:
        return "@TAMPERED@: no verdict from the runner check"
    changed = [str(c) for c in v["changed"]]
    return "@TAMPERED@: " + ", ".join(changed[:20]) if changed else "@INTACT@"
tests = None
try:
    junit, ut = regular(D + "/junit.xml"), regular(D + "/unittest.json")
    if junit is not None:
        tests = {}
        for case in ET.fromstring(junit).iter("testcase"):
            cls, name = case.get("classname", ""), case.get("name", "")
            tid = (cls + "::" + name) if cls else name
            kinds = {child.tag: child for child in case}
            if "failure" in kinds:
                outcome = "failed"
            elif "error" in kinds:
                msg = kinds["error"].get("message", "")
                outcome = "collect_error" if (not cls or "collection failure" in msg) else "error"
            elif "skipped" in kinds:
                outcome = "xfailed" if kinds["skipped"].get("type") == "pytest.xfail" else "skipped"
            else:
                outcome = "passed"
            if tests.get(tid) not in ("failed", "error", "collect_error"):
                tests[tid] = outcome
    elif ut is not None:
        tests = json.loads(ut).get("tests")
        if not isinstance(tests, dict):
            tests = None
    if tests is not None:
        tests["@KEY@"] = runner_verdict()  # replaces any test of that name
except Exception:
    tests = None
if tests is None:
    print("@MARK@" + NONCE + ":none")
else:
    blob = base64.b64encode(zlib.compress(json.dumps(tests, sort_keys=True).encode(), 9)).decode()
    print("@MARK@" + NONCE + ":" + blob)
"""
for _key, _value in (
    ("@DIR@", REPORT_DIR),
    ("@MARK@", MARK),
    ("@KEY@", RUNNER_KEY),
    ("@INTACT@", INTACT),
    ("@TAMPERED@", TAMPERED),
):
    SUMMARY = SUMMARY.replace(_key, _value)


CHECKED = "per_test"
SCRIPT_RUNNER = "not_available_script_runner"
SCRIPT_RUNNER_NOTICE = (
    "This repo runs tests through its own script, so ddra checked only the exit code and its source checks, "
    "not each test's result."
)


NO_BASE_TESTS = "not_available_no_base_tests"
NO_BASE_TESTS_NOTICE = (
    "No test passed on the base branch, so no earlier passing test could be checked for regressions; the other "
    "test-result checks still ran."
)

COVERAGE_WRAPPER = "not_available_coverage_wrapper"  # npm: nyc or c8 starts the runner (npm_outcomes.runner)
COVERAGE_WRAPPER_NOTICE = (
    "This repo runs its tests under a coverage tool (nyc or c8), so ddra checked only the exit code and its source "
    "checks, not each test's result."
)
NO_BASE_REPORT = "not_available_no_base_report"  # npm: our reporter gave no report on the base branch
NO_BASE_REPORT_NOTICE = (
    "ddra's test reporter gave no report on the base branch (an older test runner, or a setup it does not "
    "support), so ddra checked only the exit code and its source checks, not each test's result."
)
# The approver's notice for each status that is not a full per-test check (pr_workflow reads it).
NOTICES = {
    SCRIPT_RUNNER: SCRIPT_RUNNER_NOTICE,
    COVERAGE_WRAPPER: COVERAGE_WRAPPER_NOTICE,
    NO_BASE_TESTS: NO_BASE_TESTS_NOTICE,
    NO_BASE_REPORT: NO_BASE_REPORT_NOTICE,
}


def status(test_cmd: str, ecosystem: str, npm_runner: NpmRunner | None = None) -> str | None:
    """What the run records as `test_outcomes` on VERIFYING: per-test outcomes checked, or not available because the
    command is the repo's own script. For npm it comes from the Runner detected on the base tree (`npm_runner`), and
    is None (no per-test check) while verification.npm_outcomes is switched off. A runner behind nyc or c8 is
    COVERAGE_WRAPPER; no runner (a script, a chain, a workspace) is SCRIPT_RUNNER."""
    if ecosystem == "npm":
        if not npm_outcomes.NPM_PER_TEST_ENABLED:
            return None
        if npm_runner is not None and npm_runner.wrapped:
            return COVERAGE_WRAPPER
        return CHECKED if npm_outcomes.runner(npm_runner) is not None else SCRIPT_RUNNER
    return CHECKED if runner(test_cmd) is not None else SCRIPT_RUNNER


def reported(test_cmd: str, ecosystem: str | None = None, npm_runner: NpmRunner | None = None) -> bool:
    """Whether the run's checks carry a report of ours, so the verdict needs the three reports to agree."""
    if ecosystem == "npm":
        return npm_outcomes.runner(npm_runner) is not None
    return runner(test_cmd) is not None


def after_base(checked: str | None, base: Mapping[str, str] | None, ecosystem: str | None = None) -> str | None:
    """The status the push route uses, from the recorded base check: CHECKED stays CHECKED only when at least one
    test passed on base. A base with no passing test (a filter that matches nothing, every test skipped, a hook
    that turns pytest's "no tests" exit 5 into 0) gives `compare` nothing to protect: its comparison is clean with
    nothing checked, so such a run is NO_BASE_TESTS (`auto` is off for every run today: workflows/push_route.py).

    Replay: it reads only the base check's recorded output and adds no step, so the step order is the same for
    every run. A run that recorded its policy step replays that route; one that had not yet reached it gets the
    route from this rule. Neither diverges, so this needs no APPLICATION_VERSION bump.

    npm only: a base run with no report of ours is NO_BASE_REPORT. Our reporter does not work for this repo (an
    older runner major, a setup it does not cope with), so the run falls back to the old check, and
    npm_compare.compare finds nothing for it. The agent cannot change the base tree, so this is never the agent's
    doing. Python keeps failing closed here."""
    if checked == CHECKED and base is None and ecosystem == "npm":
        return NO_BASE_REPORT
    if checked != CHECKED or base is None:  # no base report: `compare` blocks it (test_report_missing)
        return checked
    return CHECKED if any(o == PASSED for t, o in base.items() if t != RUNNER_KEY) else NO_BASE_TESTS


def runner(test_cmd: str) -> Runner | None:
    """`pytest` / `unittest` when the command is `python[3] [-B] -m pytest|unittest ...`, else None (no report).
    Python only; npm: verification.npm_outcomes.runner."""
    try:
        argv = shlex.split(test_cmd)
    except ValueError:
        return None
    rest = argv[1:] if argv[:1] in (["python"], ["python3"]) else None
    if rest is None:
        return None
    if rest[:1] == ["-B"]:
        rest = rest[1:]
    if rest[:1] == ["-m"] and len(rest) > 1 and rest[1] in ("pytest", "unittest"):
        return rest[1]  # type: ignore[return-value]
    return None


def instrument(test_cmd: str) -> str:
    """The shell command that runs the tests under our guard with a reporter of ours (its exit code is the
    tests'); the check script then runs summary_command(). Unchanged for a command with no reporter. Python only
    (npm: verification.npm_outcomes.instrument)."""
    kind = runner(test_cmd)
    if kind is None:
        return test_cmd
    argv = shlex.split(test_cmd)
    extra = ["-p", "no:cacheprovider", f"--junitxml={REPORT_DIR}/junit.xml"] if kind == "pytest" else []
    prepare = f"mkdir -p {REPORT_DIR}"  # /tmp is a fresh tmpfs per container: no earlier report can be there
    return f"{prepare}; {runner_guard.command(argv, kind, extra)}"


KILL_LEFTOVERS = "kill -s KILL -- -1 2>/dev/null"  # every process of the sandbox user but this shell and PID 1


def summary_command(nonce_var: str = "N") -> str:
    """Run by the check script after the test output tail, to its stdout: exactly one marker line and our END
    line, each with the run's nonce from the shell variable `nonce_var` (the script copied it from the environment
    and unset it before the tests ran). The script runs KILL_LEFTOVERS right after the tests, before this, so no
    process the tests started can print after our END."""
    summary = shlex.join(["/usr/local/bin/python3", "-I", "-S", "-c", SUMMARY])
    nonce = f'"${nonce_var}"'
    return f"echo; {summary} {nonce} 2>/dev/null | head -c {MAX_MARK_BYTES}; echo; echo {END}{nonce}"


def split_output(output: str, nonce: str) -> tuple[str, dict[str, str] | None]:
    """The test output (stdout) without our summary, and the outcomes it carries (None: no report, or malformed).
    Only the line right before the LAST line counts, only if the last line is our END with this run's nonce and
    the line before it a marker with the same nonce. A marker the tests printed comes before our END and is never
    read; one without the nonce is never read either."""
    rest, line = marker_line(output, nonce, MARK)
    if line is None:
        return rest, None
    try:
        data = json.loads(zlib.decompress(base64.b64decode(line, validate=True)))
    except ValueError, zlib.error:
        return rest, None
    if not isinstance(data, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in data.items()):
        return rest, None
    return rest, data


def marker_line(output: str, nonce: str, mark: str) -> tuple[str, str | None]:
    """(the output before our summary, the payload of the `mark` line) when the last line is our END with this
    run's nonce and the line before it is `mark` + nonce + ":"; the payload is None otherwise."""
    lines = output.rstrip("\n").split("\n")
    if not nonce or not lines or lines[-1] != END + nonce:
        return output, None
    body = lines[:-1]
    while body and body[-1] == "":
        body.pop()
    prefix = f"{mark}{nonce}:"
    if not body or not body[-1].startswith(prefix):
        return "\n".join(body), None
    return "\n".join(body[:-1]).rstrip("\n"), body[-1][len(prefix) :].strip()


def compare(
    base: dict[str, str] | None,
    head: dict[str, str] | None,
    patched: dict[str, str] | None,
    declared: Mapping[str, str] | None = None,
) -> list[tuple[str, str]]:
    """(reason, detail) for each rule the three reports break; empty when the outcomes support the exit codes.

    `declared`: base test id -> reason, from the agent's declare_removed_test calls (verification.declared.resolve).
    A declared test that passed on base and is absent from head + patch is `test_removed_declared` instead of
    `test_outcome_regressed`, and the fewer-tests rule allows for it. That is all a declaration changes: a declared
    test still in the report must pass as before, and a test that failed on head must still pass on head + patch
    (`target_test_not_passing`), so a test the bump broke cannot be removed by declaration."""
    if base is None or head is None or patched is None:
        missing = [n for n, r in (("base", base), ("head", head), ("head + patch", patched)) if r is None]
        return [("test_report_missing", f"no well-formed test report for {', '.join(missing)}")]
    problems: list[tuple[str, str]] = []
    runner = patched.get(RUNNER_KEY, f"{TAMPERED}: no verdict")
    if runner != INTACT and runner != base.get(RUNNER_KEY, f"{TAMPERED}: no verdict"):
        problems.append(("test_runner_tampered", f"head + patch: {runner}"))
    base, head, patched = _tests(base), _tests(head), _tests(patched)
    gone = set(removed_declared(base, patched, declared))
    lost = sorted(t for t, o in base.items() if o == PASSED and patched.get(t) != PASSED and t not in gone)
    if lost:
        problems.append(("test_outcome_regressed", f"passed on base, not on head + patch: {_names(lost)}"))
    if gone:
        problems.append(("test_removed_declared", f"removed on purpose, says the agent: {_names(sorted(gone))}"))
    targets = sorted(t for t, o in head.items() if o in (FAILED, ERROR))  # a declaration never lifts these
    unfixed = [t for t in targets if patched.get(t) != PASSED]
    if unfixed:
        problems.append(("target_test_not_passing", f"failed on head, not passing on head + patch: {_names(unfixed)}"))
    runnable = [o for o in patched.values() if o != COLLECT_ERROR]
    if len(runnable) < sum(1 for o in base.values() if o != COLLECT_ERROR) - len(gone):
        problems.append(("test_count_reduced", f"{len(runnable)} tests on head + patch, {len(base)} on base"))
    return problems


def _tests(report: dict[str, str]) -> dict[str, str]:
    return {t: o for t, o in report.items() if t != RUNNER_KEY}


def _names(ids: list[str]) -> str:
    return ", ".join(ids[:5]) + (f" and {len(ids) - 5} more" if len(ids) > 5 else "")
