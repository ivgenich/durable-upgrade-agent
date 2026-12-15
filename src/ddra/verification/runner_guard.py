"""The runtime runner check: our code starts the test process, watches the runner's entry points, and says whether
the tests changed them.

`python -m pytest ARGS` runs as `python -c GUARD ARGS` and `python -m unittest ARGS` as the same guard in unittest
mode. The guard is our text in the command (never a file in the work area). Before any repository code is
imported it:

1. saves `os._exit` and `sys.exit`, and creates its verdict file (O_EXCL, never through a link);
2. imports pytest, pluggy and unittest with the repository's folders taken off `sys.path`, so a `pytest.py`,
   `pluggy.py` or `_pytest.py` in the repo is never the runner;
3. records the identity of each watched object (WATCHED_*): the functions and classes in the dicts of the runner's
   classes and modules, each function's `__code__`, a few builtins, `os._exit`, `sys.exit`, the `sys.modules`
   entries of those modules, and the guard's own plugin and result classes.

At session end (pytest: first in `pytest_sessionfinish`, before the junit is written; unittest: when the run
returns) and again after the runner returns, it compares every watched entry. Any entry that is not the same
object (or a function whose code changed) is named in the verdict. It writes the verdict and ends the process with
the saved `os._exit`, so no atexit hook of the tests runs after it. verification.outcomes turns a change, or no
verdict, into `test_runner_tampered`.

What it catches: tampering that leaves the standard entry points replaced at session end (`Function.runtest`,
`TestCase.run`, `TestCase.assertEqual`, `builtins.AssertionError`, ...), whatever syntax did it. What it does not:
a process that ends before session end (the outcome check sees no report), tampering undone before session end,
patches of objects it does not watch, and code that attacks the guard itself (walking frames or the garbage
collector to reach its records, or racing its last write). It is a heuristic like the source gates; the human
approving the diff is the control.
"""

import shlex

REPORT_DIR = "/tmp/ddra-report"  # noqa: S108 - inside the check container's own tmpfs
RUNNER_FILE = f"{REPORT_DIR}/runner.json"
NONCE_ENV = "DDRA_RUN_NONCE"

# (module, class names): every function, descriptor and class in each class's own dict is watched. Not pytest's
# Config: its legacypath plugin replaces `Config._getini_unknown_type` itself, at configure, until unconfigure.
WATCHED_CLASSES = (
    ("_pytest.python", ("Function", "Class", "Module", "PyobjMixin")),
    ("_pytest.nodes", ("Item", "Node", "Collector")),
    ("_pytest.runner", ("CallInfo", "SetupState")),
    ("_pytest.reports", ("TestReport", "BaseReport", "CollectReport")),
    ("_pytest.junitxml", ("LogXML", "_NodeReporter")),
    ("_pytest.unittest", ("TestCaseFunction", "UnitTestCase")),
    ("_pytest.main", ("Session",)),
    ("pluggy._hooks", ("HookCaller", "_HookCaller", "HookImpl")),
    ("pluggy._manager", ("PluginManager",)),
    ("unittest.case", ("TestCase", "FunctionTestCase", "_Outcome")),
    ("unittest.result", ("TestResult",)),
    ("unittest.suite", ("BaseTestSuite", "TestSuite")),
    ("unittest.runner", ("TextTestRunner", "TextTestResult")),
    ("unittest.main", ("TestProgram",)),
    ("unittest.loader", ("TestLoader",)),
)
# Modules whose module-level functions and classes are watched.
WATCHED_MODULES = (
    "_pytest.python",
    "_pytest.runner",
    "_pytest.reports",
    "_pytest.junitxml",
    "_pytest.unittest",
    "_pytest.skipping",
    "_pytest.outcomes",
    "_pytest.main",
    "pluggy._callers",
    "unittest",
    "unittest.case",
    "unittest.result",
    "unittest.suite",
    "unittest.runner",
    "unittest.main",
    "unittest.loader",
)
WATCHED_BUILTINS = (
    "AssertionError", "BaseException", "Exception", "SystemExit", "KeyboardInterrupt", "isinstance", "issubclass",
    "getattr", "setattr", "type", "__import__", "print",
)  # fmt: skip

GUARD = r"""
import os, sys
def _ddra_guard(_exit=os._exit, _sysexit=sys.exit, _args=sys.argv[1:]):
    import builtins, importlib, json, types
    kind, report_dir, runner_file = "@KIND@", "@DIR@", "@FILE@"
    os.environ.pop("@NONCE@", None)
    _dumps, _open, _write, _trunc, _close = json.dumps, os.open, os.pwrite, os.ftruncate, os.close
    os.makedirs(report_dir, exist_ok=True)
    try:  # created before any test runs, never through a link; anything already there fails the run
        verdict_fd = _open(runner_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    except OSError:
        _sysexit("ddra: the runner report path was taken before the tests ran")
    here = os.path.realpath(os.getcwd())
    def in_repo(p):
        r = os.path.realpath(p or ".")
        return r == here or r.startswith(here.rstrip("/") + "/")
    saved_path = list(sys.path)
    sys.path[:] = [p for p in saved_path if not in_repo(p)]
    modules = {}
    try:
        names = [m for m, _ in @CLASSES@] + list(@MODULES@)
        for name in dict.fromkeys(names):
            if kind == "unittest" and not name.startswith("unittest"):
                continue
            modules[name] = importlib.import_module(name)
        if kind == "pytest":
            import pytest
    finally:
        sys.path[:] = saved_path
    MISSING = object()
    watched = []
    def code_of(v):
        return getattr(getattr(v, "__func__", v), "__code__", None)
    def watch(label, ns, keys=None):
        for k in list(ns if keys is None else keys):
            v = ns.get(k, MISSING)
            if v is MISSING:
                continue
            if keys is None and not isinstance(v, (types.FunctionType, type, classmethod, staticmethod, property,
                                                   types.BuiltinFunctionType)):
                continue
            watched.append((label + "." + k, ns, k, v, code_of(v)))
    for mod, classes in @CLASSES@:
        if mod in modules:
            for cname in classes:
                cls = vars(modules[mod]).get(cname)
                if isinstance(cls, type):
                    watch(mod + "." + cname, vars(cls))
    for name in @MODULES@:
        if name in modules:
            watch(name, vars(modules[name]))
    watch("sys.modules", sys.modules, list(modules))
    watch("builtins", vars(builtins), @BUILTINS@)
    watch("os", vars(os), ["_exit"])
    watch("sys", vars(sys), ["exit", "modules"])
    def changed():
        out = []
        for label, ns, k, v, code in watched:
            now = ns.get(k, MISSING)
            if now is not v or code_of(now) is not code:
                out.append(label)
        return out
    seen = []
    rc = 1
    try:
        if kind == "pytest":
            class DdraRunnerGuard:
                @pytest.hookimpl(tryfirst=True)
                def pytest_sessionfinish(self, session, exitstatus):
                    seen.append(changed())
            watch("guard.DdraRunnerGuard", vars(DdraRunnerGuard))
            watch("guard", vars(sys.modules["__main__"]), ["_ddra_guard"])
            rc = int(pytest.main(_args, plugins=[DdraRunnerGuard()]))
        else:
            rc = _ddra_unittest(_args, watch, seen, changed, _open, report_dir)
    except SystemExit as e:
        if not isinstance(e.code, int):
            print(e.code, file=sys.stderr)
        rc = e.code if isinstance(e.code, int) else 1
    except BaseException:
        import traceback
        traceback.print_exc()
        rc = 1
    final = changed()
    found = sorted(set((seen[0] if seen else []) + final))
    data = _dumps({"changed": found, "session": bool(seen)}).encode()
    _trunc(verdict_fd, 0)
    _write(verdict_fd, data, 0)
    _close(verdict_fd)
    for stream in (sys.stdout, sys.stderr, sys.__stdout__, sys.__stderr__):
        try:
            stream.flush()
        except BaseException:
            pass
    _exit(rc)
"""

UNITTEST_RUN = r"""
def _ddra_unittest(args, watch, seen, changed, _open, report_dir):
    import json, sys, unittest
    try:  # created before any test runs, never through a link; anything already there fails the run
        report = _open(report_dir + "/unittest.json", os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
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
    watch("guard.R", vars(R))
    watch("guard", vars(sys.modules["__main__"]), ["_ddra_guard", "_ddra_unittest"])
    sys.argv[:] = ["python -m unittest", *args]
    runner = unittest.TextTestRunner(resultclass=R)
    prog = unittest.main(module=None, argv=sys.argv, exit=False, testRunner=runner)
    seen.append(changed())
    with os.fdopen(report, "w") as f:
        json.dump({"tests": out}, f)
    return 0 if prog.result.wasSuccessful() else 1
"""


def source(kind: str) -> str:
    """The guard program for `pytest` or `unittest`."""
    text = (UNITTEST_RUN if kind == "unittest" else "") + GUARD
    for key, value in (
        ("@KIND@", kind),
        ("@DIR@", REPORT_DIR),
        ("@FILE@", RUNNER_FILE),
        ("@NONCE@", NONCE_ENV),
        ("@CLASSES@", repr(WATCHED_CLASSES)),
        ("@MODULES@", repr(WATCHED_MODULES)),
        ("@BUILTINS@", repr(list(WATCHED_BUILTINS))),
    ):
        text = text.replace(key, value)
    return text + "\n_ddra_guard()\n"


def command(argv: list[str], kind: str, extra: list[str]) -> str:
    """`python [-B] -m pytest|unittest ARGS` as `python [-B] -c GUARD ARGS EXTRA`."""
    at = argv.index("-m")
    return shlex.join([*argv[:at], "-c", source(kind), *argv[at + 2 :], *extra])
