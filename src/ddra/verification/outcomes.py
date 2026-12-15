"""Per-test outcomes, so the verdict does not rest on the exit code alone (Python, `-m pytest` / `-m unittest`).

The exit code is the one number repository code controls most easily: `os._exit(0)`, a replaced `TestCase.run`, a
shadowed module. Here each test's outcome is recorded by a reporter that is not repository code:

  pytest      `--junitxml` to /tmp/ddra-report (pytest's own reporter, `-p no:cacheprovider`)
  unittest    `python -m unittest ARGS` runs as `python -c UNITTEST_HARNESS ARGS`: the same TestProgram, with a
              result class of ours that writes each test's outcome to /tmp/ddra-report
  a script    (`python scripts/ci-unittest.py`): no report; the verdict falls back to the exit code plus the gates

After the tests, SUMMARY (stdlib only, `python3 -I -S`, started by our script, not by the tests) reads the report and
prints one marker line. The verdict then requires, on base, head and head + patch: a well-formed report (a process
that ends itself early leaves none, so this fails closed); every test that passed on base passes on head + patch;
every test that failed on head passes on head + patch, not skipped and not xfail; and no fewer tests than base.

What this does NOT stop: code in the test process can still write a forged report (it runs as the same user, before
our summariser). It raises the bar (a forger must know the report format and path) but it is a heuristic like the
gates; the human approving the diff is the control. See docs/THREAT_MODEL.md.
"""

import base64
import json
import shlex
import zlib
from typing import Literal

REPORT_DIR = "/tmp/ddra-report"  # noqa: S108 - inside the check container's own tmpfs
MARK = "DDRA-OUTCOMES:"
END = "DDRA-OUTCOMES-END"  # printed by the check script itself, after the summariser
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

UNITTEST_HARNESS = r"""
import json, os, sys, unittest
os.makedirs("@DIR@", exist_ok=True)
try:  # created before any test runs, never through a link; anything already there fails the run
    REPORT = os.open("@DIR@/unittest.json", os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
except OSError:
    sys.exit("ddra: the test report path was taken before the tests ran")
out = {}
def rec(test, outcome):
    tid = test.id()
    if tid.startswith("unittest.loader._FailedTest") or type(test).__name__ == "_ErrorHolder":
        outcome = "collect_error" if outcome in ("error", "failed") else outcome
    if out.get(tid) in ("failed", "error", "collect_error"):
        return
    out[tid] = outcome
class R(unittest.TextTestResult):
    def addSuccess(self, t):
        super().addSuccess(t); rec(t, "passed")
    def addFailure(self, t, e):
        super().addFailure(t, e); rec(t, "failed")
    def addError(self, t, e):
        super().addError(t, e); rec(t, "error")
    def addSkip(self, t, r):
        super().addSkip(t, r); rec(t, "skipped")
    def addExpectedFailure(self, t, e):
        super().addExpectedFailure(t, e); rec(t, "xfailed")
    def addUnexpectedSuccess(self, t):
        super().addUnexpectedSuccess(t); rec(t, "xpassed")
    def addSubTest(self, t, s, e):
        super().addSubTest(t, s, e)
        if e is not None:
            out[t.id()] = "failed"
sys.argv[0] = "python -m unittest"
prog = unittest.main(module=None, argv=sys.argv, exit=False, testRunner=unittest.TextTestRunner(resultclass=R))
with os.fdopen(REPORT, "w") as f:
    json.dump({"tests": out}, f)
sys.exit(0 if prog.result.wasSuccessful() else 1)
""".replace("@DIR@", REPORT_DIR)

SUMMARY = r"""
import base64, json, os, sys, zlib
import stat
import xml.etree.ElementTree as ET
D = "@DIR@"
def regular(path):
    # A regular file, opened without following a link; a directory, link or anything else is no report.
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError:
        return None
    with os.fdopen(fd, "rb") as f:
        return f.read() if stat.S_ISREG(os.fstat(f.fileno()).st_mode) else None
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
except Exception:
    tests = None
if tests is None:
    print("@MARK@none")
else:
    blob = base64.b64encode(zlib.compress(json.dumps(tests, sort_keys=True).encode(), 9)).decode()
    print("@MARK@" + blob)
""".replace("@DIR@", REPORT_DIR).replace("@MARK@", MARK)


CHECKED = "per_test"
SCRIPT_RUNNER = "not_available_script_runner"
SCRIPT_RUNNER_NOTICE = (
    "This repo runs tests through its own script, so ddra checked only the exit code and its source checks, "
    "not each test's result."
)


def status(test_cmd: str, ecosystem: str) -> str | None:
    """What the run records as `test_outcomes`: per-test outcomes checked, or not available because the command is
    the repo's own script. None for npm, which has no per-test check."""
    if ecosystem == "npm":
        return None
    return CHECKED if runner(test_cmd) is not None else SCRIPT_RUNNER


def runner(test_cmd: str) -> Runner | None:
    """`pytest` / `unittest` when the command is `python[3] [-B] -m pytest|unittest ...`, else None (no report)."""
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
    """The shell command that runs the tests with a reporter of ours (its exit code is the tests'); the check
    script then runs summary_command(). Unchanged for a command with no reporter."""
    kind = runner(test_cmd)
    if kind is None:
        return test_cmd
    argv = shlex.split(test_cmd)
    if kind == "pytest":
        tests = shlex.join([*argv, "-p", "no:cacheprovider", f"--junitxml={REPORT_DIR}/junit.xml"])
    else:
        at = argv.index("-m")
        tests = shlex.join([*argv[:at], "-c", UNITTEST_HARNESS, *argv[at + 2 :]])
    prepare = f"mkdir -p {REPORT_DIR}"  # /tmp is a fresh tmpfs per container: no earlier report can be there
    return f"{prepare}; {tests}"


def summary_command() -> str:
    """Run by the check script after the test output tail, to its own stdout (no file the tests could replace):
    exactly one marker line, then our END line. The tests' own output comes before it and cannot follow it."""
    summary = shlex.join(["/usr/local/bin/python3", "-I", "-S", "-c", SUMMARY])
    return f"echo; {summary} 2>/dev/null | head -c {MAX_MARK_BYTES}; echo; echo {END}"


def split_output(output: str) -> tuple[str, dict[str, str] | None]:
    """The test output without our summary, and the outcomes it carries (None: no report, or malformed). Only the
    line right before the LAST END line counts, and only if it is a marker: a marker the tests printed comes
    before our END and is never read."""
    lines = output.rstrip("\n").split("\n")
    if not lines or lines[-1] != END:
        return output, None
    body = lines[:-1]
    while body and body[-1] == "":
        body.pop()
    if not body or not body[-1].startswith(MARK):
        return "\n".join(body), None
    line = body[-1][len(MARK) :].strip()
    rest = "\n".join(body[:-1]).rstrip("\n")
    try:
        data = json.loads(zlib.decompress(base64.b64decode(line, validate=True)))
    except ValueError, zlib.error:
        return rest, None
    if not isinstance(data, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in data.items()):
        return rest, None
    return rest, data


def compare(
    base: dict[str, str] | None, head: dict[str, str] | None, patched: dict[str, str] | None
) -> list[tuple[str, str]]:
    """(reason, detail) for each rule the three reports break; empty when the outcomes support the exit codes."""
    if base is None or head is None or patched is None:
        missing = [n for n, r in (("base", base), ("head", head), ("head + patch", patched)) if r is None]
        return [("test_report_missing", f"no well-formed test report for {', '.join(missing)}")]
    problems: list[tuple[str, str]] = []
    lost = sorted(t for t, o in base.items() if o == PASSED and patched.get(t) != PASSED)
    if lost:
        problems.append(("test_outcome_regressed", f"passed on base, not on head + patch: {_names(lost)}"))
    targets = sorted(t for t, o in head.items() if o in (FAILED, ERROR))
    unfixed = [t for t in targets if patched.get(t) != PASSED]
    if unfixed:
        problems.append(("target_test_not_passing", f"failed on head, not passing on head + patch: {_names(unfixed)}"))
    runnable = [o for o in patched.values() if o != COLLECT_ERROR]
    if len(runnable) < sum(1 for o in base.values() if o != COLLECT_ERROR):
        problems.append(("test_count_reduced", f"{len(runnable)} tests on head + patch, {len(base)} on base"))
    return problems


def _names(ids: list[str]) -> str:
    return ", ".join(ids[:5]) + (f" and {len(ids) - 5} more" if len(ids) > 5 else "")
