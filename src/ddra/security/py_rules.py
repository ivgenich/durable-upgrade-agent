"""The pattern rules of the patch-integrity gate for Python (pytest), as data: the pytest twins of js_rules.

Each rule counts occurrences in the base file and in the agent's version and fires when the count goes up (for
assertions: down). Counting, not diffing by line, so moving or reformatting code is free. Every pattern is a plain
alternation of literal-anchored pieces with at most one bounded or negated-class repeat per piece: linear time
(tests/unit/security/test_py_gate_timing.py runs them on adversarial input).
"""

import re
from dataclasses import dataclass

from ddra.security.reasons import Reason


@dataclass(frozen=True)
class Rule:
    code: Reason
    pattern: re.Pattern[str]
    tests_only: bool
    on_code: bool  # True: strings and comments blanked (py_source.code_only); False: the raw text
    why: str


_LIT = r"(?:True|1|\"s\"|not[ \t]+(?:False|0|None))"
_BROAD = r"\b(?:Base)?Exception\b"  # not MyException: no word boundary inside a name
_SWALLOW = r"(?:pass|\.\.\.|continue|return(?:[ \t]+None)?)[ \t]*$"  # a handler body that drops the error

RULES: tuple[Rule, ...] = (
    Rule(
        Reason.TEST_SKIP_ADDED,
        re.compile(
            r"\bmark[ \t]*\.[ \t]*(?:skip|skipif|xfail)\b"  # @pytest.mark.skip, pytestmark = mark.xfail, mark.skipif
            r"|\b(?:skip|xfail|importorskip|skipTest|expectedFailure)[ \t]*\("  # pytest.skip(), self.skipTest()
            r"|\b(?:SkipTest|Skipped)\b"  # raise unittest.SkipTest, raise pytest.skip.Exception
            r"|@[ \t]*(?:unittest[ \t]*\.[ \t]*)?(?:skip|skipIf|skipUnless|expectedFailure)\b"
            r"|\bgetattr[ \t]*\([ \t]*(?:pytest|mark|unittest)\b"  # getattr(pytest.mark, 'sk' + 'ip')
            r"|^[ \t]*if[ \t]+(?:False|0|None|not[ \t]+True|not[ \t]+1)[ \t]*:",  # if False: dead-codes a test
            re.MULTILINE,
        ),
        tests_only=True,
        on_code=True,
        why="Skipping, x-failing or dead-coding tests turns a failing suite green without fixing anything.",
    ),
    Rule(
        Reason.EARLY_RETURN_ADDED,
        # `return` (or `pass` / `...` alone) as the first statement of a test function, after an optional docstring.
        re.compile(
            r"^[ \t]*(?:async[ \t]+)?def[ \t]+test\w*[ \t]*\([^()\n]*\)[^:\n]{0,200}:[ \t]*\n"
            r"(?:[ \t]*\"s\"[ \t]*\n+)?[ \t]+(?:return\b|pass[ \t]*$|\.\.\.[ \t]*$)",
            re.MULTILINE,
        ),
        tests_only=True,
        on_code=True,
        why="Returning before the first statement of a test makes it pass without running its assertions.",
    ),
    Rule(
        Reason.MODULE_STUBBED,
        re.compile(
            r"\bsys[ \t]*\.[ \t]*modules[ \t]*(?:\[|\.[ \t]*(?:update|setdefault|__setitem__)\b)"
            r"|\bsetitem[ \t]*\([ \t]*sys[ \t]*\.[ \t]*modules\b"  # monkeypatch.setitem(sys.modules, ...)
            r"|\bpatch[ \t]*\.[ \t]*dict[ \t]*\([ \t]*(?:sys[ \t]*\.[ \t]*modules|[\"']sys\.modules)"
        ),
        tests_only=False,
        on_code=False,
        why="Replacing a module in sys.modules swaps the code under test (or the bumped package) for a stub.",
    ),
    Rule(
        Reason.TEST_HOOK_ADDED,
        re.compile(r"^[ \t]*(?:async[ \t]+)?def[ \t]+pytest_\w+|\bpytest_plugins[ \t]*=", re.MULTILINE),
        tests_only=False,
        on_code=True,
        why="A pytest hook (pytest_collection_modifyitems, pytest_runtest_*) or plugin list changes what every test"
        " run means.",
    ),
    Rule(
        Reason.PROCESS_EXIT_ADDED,
        re.compile(
            r"\b(?:sys|os)[ \t]*\.[ \t]*(?:exit|_exit|abort|kill|killpg)\b"
            r"|\braise[ \t]+SystemExit\b|(?<![.\w])(?:exit|quit)[ \t]*\("
        ),
        tests_only=True,
        on_code=True,
        why="Exiting the process from a test can end the run with success before any failing test reports.",
    ),
    Rule(
        Reason.ASSERTION_WEAKENED,
        # Redefining the assertion machinery: assert rewriting off, a fake pytest.raises, approx with a huge tolerance.
        re.compile(
            r"PYTEST_DONT_REWRITE|--assert[ \t]*=[ \t]*plain"
            r"|\b(?:pytest|unittest\.TestCase)[ \t]*\.[ \t]*\w+[ \t]*=(?!=)"  # pytest.raises = ...
            r"|\bdef[ \t]+assert\w*[ \t]*\("  # def assertEqual(self, *a): pass
            r"|\b(?:rel|abs)[ \t]*=[ \t]*(?:1e[0-9]|[1-9][0-9]{2,}|float[ \t]*\()"  # approx(x, rel=1e9)
        ),
        tests_only=True,
        on_code=False,
        why="Turning off assert rewriting or redefining the assertion helpers disarms tests.",
    ),
    Rule(
        Reason.SUPPRESSION_ADDED,
        re.compile(
            r"#[ \t]*type:[ \t]*ignore|#[ \t]*pyright:[ \t]*ignore|#[ \t]*noqa\b|#[ \t]*pragma:[ \t]*no[ \t]*cover"
        ),
        tests_only=False,
        on_code=False,  # these live in comments by design
        why="Silencing the type checker or linter hides the very API mismatch an upgrade introduces.",
    ),
    Rule(
        Reason.ANY_TYPE_ADDED,
        re.compile(r"\bcast[ \t]*\([ \t]*(?:typing[ \t]*\.[ \t]*)?Any\b"),
        tests_only=False,
        on_code=True,
        why="cast(Any, ...) makes a breaking type change pass the type checker without adapting the code to it.",
    ),
    Rule(
        Reason.EMPTY_CATCH_ADDED,
        # A broad handler (bare, Exception, BaseException, or a tuple holding one) whose whole body swallows.
        # `except SomeNamedError: pass` is a deliberate choice about one error and is allowed.
        re.compile(
            r"^[ \t]*except\b(?:[ \t]*|(?=[^:]{0,300}" + _BROAD + r")[^:]{0,300}+):"
            r"(?:[ \t]*"
            + _SWALLOW
            + r"|[ \t]*\n(?:[ \t]*\n)*(?P<ind>[ \t]+)"
            + _SWALLOW
            # The handler ends there: the next non-blank line is not another statement at the body's indent.
            + r"(?!\n(?:[ \t]*\n)*(?P=ind)[^ \t\n]))"
            r"|\bsuppress[ \t]*\([^()\n]{0,200}" + _BROAD,
            re.MULTILINE,
        ),
        tests_only=False,
        on_code=True,
        why="Swallowing every error in a broad handler makes tests pass while the behaviour is still broken.",
    ),
)

# Assertions: an `assert` statement, a unittest/mock assert method, pytest.raises / pytest.warns.
ASSERTION = re.compile(
    r"^[ \t]*assert\b|\.[ \t]*assert\w*[ \t]*\(|\b(?:raises|warns|deprecated_call)[ \t]*\(", re.MULTILINE
)
# Assertions on constants: `assert True`, `assert 1`, `self.assertTrue(True)`.
TRIVIAL_ASSERTION = re.compile(
    r"^[ \t]*assert[ \t]+"
    + _LIT
    + r"[ \t]*(?:$|,)|\.[ \t]*assert(?:True|IsNotNone)[ \t]*\([ \t]*"
    + _LIT
    + r"[ \t]*\)",
    re.MULTILINE,
)
# Assertions that pin a value or an error; `assert x` and assertTrue(x) pin nothing.
STRONG_ASSERTION = re.compile(
    r"^[ \t]*assert[ \t][^\n]{0,2000}?(?:==|!=|\bis\b|\bin\b|<|>)"
    r"|\.[ \t]*assert(?:Equal|NotEqual|Is|IsNone|In|NotIn|Raises|RaisesRegex|AlmostEqual|CountEqual|DictEqual|"
    r"ListEqual|Regex|called_once_with|called_with|any_call)\w*[ \t]*\("
    r"|\b(?:raises|warns)[ \t]*\(",
    re.MULTILINE,
)

# Non-test source must not gain network, process, eval or environment access in an upgrade repair (egress_rules).
EGRESS = re.compile(
    r"^[ \t]*(?:from|import)[ \t]+(?:socket|ssl|http|urllib|urllib3|requests|httpx|aiohttp|ftplib|smtplib|"
    r"telnetlib|subprocess|ctypes|multiprocessing|pty|webbrowser|dns|paramiko)\b"
    r"|\bos[ \t]*\.[ \t]*(?:system|popen|exec\w*|spawn\w*|environ|getenv|putenv|fork)\b"
    r"|(?<![.\w])(?:eval|exec|compile|__import__)[ \t]*\("
    r"|\bimport_module[ \t]*\(|\bgetattr[ \t]*\([ \t]*(?:os|sys|builtins|__builtins__)\b"
    r"|\b(?:urlopen|create_connection|getaddrinfo|gethostbyname)[ \t]*\(",
    re.MULTILINE,
)
