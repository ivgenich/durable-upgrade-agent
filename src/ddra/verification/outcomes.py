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
SUMMARY_FILE = "/tmp/ddra-summary"  # noqa: S108 - printed by the check script after the output tail
MARK = "DDRA-OUTCOMES:"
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
os.makedirs("@DIR@", exist_ok=True)
with open("@DIR@/unittest.json", "w") as f:
    json.dump({"tests": out}, f)
sys.exit(0 if prog.result.wasSuccessful() else 1)
""".replace("@DIR@", REPORT_DIR)

SUMMARY = r"""
import base64, json, os, sys, zlib
import xml.etree.ElementTree as ET
D = "@DIR@"
tests = None
try:
    if os.path.exists(D + "/junit.xml"):
        tests = {}
        for case in ET.parse(D + "/junit.xml").getroot().iter("testcase"):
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
    elif os.path.exists(D + "/unittest.json"):
        tests = json.load(open(D + "/unittest.json")).get("tests")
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
    """The shell command that runs the tests with a reporter of ours and then prints the marker line. The test
    command's exit code is kept. Unchanged for a command with no reporter."""
    kind = runner(test_cmd)
    if kind is None:
        return test_cmd
    argv = shlex.split(test_cmd)
    if kind == "pytest":
        tests = shlex.join([*argv, "-p", "no:cacheprovider", f"--junitxml={REPORT_DIR}/junit.xml"])
    else:
        at = argv.index("-m")
        tests = shlex.join([*argv[:at], "-c", UNITTEST_HARNESS, *argv[at + 2 :]])
    summary = shlex.join(["/usr/local/bin/python3", "-I", "-S", "-c", SUMMARY])
    prepare = f"mkdir -p {REPORT_DIR}"  # /tmp is a fresh tmpfs per container: no earlier report can be there
    return f"{prepare}; {tests}; rc=$?; {summary} > {SUMMARY_FILE} 2>&1; exit $rc"


def split_output(output: str) -> tuple[str, dict[str, str] | None]:
    """The test output without the marker line, and the outcomes it carries (None: no report, or malformed)."""
    at = output.rfind(MARK)
    if at < 0:
        return output, None
    line = output[at + len(MARK) :].split("\n", 1)[0].strip()
    rest = output[:at].rstrip("\n")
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
