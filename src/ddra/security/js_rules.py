"""The pattern rules of the patch-integrity gate, as data.

Each rule counts occurrences in the base file and in the agent's version. A rule fires when the count goes up
(or, for assertions, down). Counting instead of diffing by line means moving or reformatting code is free, and
rewriting a test to call a new API (`glob.sync` -> `globSync`) changes no count at all.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass

from ddra.security.reasons import Reason

_TEST_FN = r"\b(?:describe|context|suite|it|test|specify|bench)"
# A member in a chain like `it.concurrent.skip`. It is never a test-function name itself, so a match starts only at
# the first name of a chain: `it.it.it.it...` is scanned once (linear), not once from every `it` (quadratic).
_MEMBER = r"(?!(?:describe|context|suite|it|test|specify|bench)\b)\w+"
_MODIFIERS = r"(?:skip|only|todo|skipIf|runIf|failing|fails|fixme)"  # jest/vitest/playwright skip family
_OLD_MODIFIERS = r"(?:skip|only|todo|skipIf|runIf)"  # after `)`: `run(suite).failing` is a stats field, not a test
_OPT = r"(?:skip|todo|only)"  # node:test option keys
# The start of a test call, up to the argument that may be its options object: `it(`, `test.concurrent('name', `.
# The first argument is matched only when it holds no bracket, so one start scans one argument list (linear).
# It starts with a non-blank, so the blanks after `(` are matched one way only (linear on `it(` + blanks).
_TEST_CALL = _TEST_FN + r"(?:\s*\??\.\s*" + _MEMBER + r")*\s*\(\s*(?:[^(){};,\s][^(){};,]*,\s*)?"
# The same on raw text, where the name is still a string that may hold commas or brackets.
_TEST_CALL_RAW = (
    _TEST_FN + r"(?:\s*\??\.\s*" + _MEMBER + r")*\s*\(\s*"
    r"(?:(?:'[^'\n]*'|\"[^\"\n]*\"|`[^`]*`|[\w$.]+)\s*,\s*)?"
)
# An object literal's keys up to the one we look for: `{ timeout: 5, ` (no nested object or call).
_KEYS_BEFORE = r"\{(?:[^{}()]*?,)?\s*"
_RUNNER = r"(?:describe|context|suite|it|test|specify|expect|assert)\b"  # what a test may not redefine
# A literal: what is left of a string after code_only blanks it, a number, true/false/null/undefined, [] or {}.
_LIT = r"(?:''|\"\"|``|-?\d[\d_.eExXa-fA-F]*n?|true|false|null|undefined|NaN|\[\s*\]|\{\s*\})"


# A literal table (it.each([[1, 2]]), it.each`a | b`) and a test call of any shape (it(, test.only(, it.each(x)().
_LITERAL_EACH = re.compile(_TEST_FN + r"(?:\s*\??\.\s*" + _MEMBER + r")*?\s*\??\.\s*each\s*(?:\(\s*\[|`)")
_TEST_CALLS = re.compile(r"(?<![.\w$])" + _TEST_FN.removeprefix(r"\b") + r"(?:\s*\??\.\s*" + _MEMBER + r")*\s*\(")


def _fewer(pattern: re.Pattern[str], old: str, new: str) -> bool:
    return len(pattern.findall(new)) < len(pattern.findall(old))


@dataclass(frozen=True)
class Rule:
    code: Reason
    pattern: re.Pattern[str]
    tests_only: bool  # apply only to test files
    on_code: bool  # True: match on code with comments/strings removed; False: match the raw text
    why: str
    source_only: bool = False  # apply only to files that are not test files
    # A further condition on (old text, new text) for the rule to fire, after its count went up. None: none.
    only_if: Callable[[str, str], bool] | None = None


RULES: tuple[Rule, ...] = (
    Rule(
        Reason.TEST_SKIP_ADDED,
        re.compile(
            _TEST_FN
            + r"(?:\s*\??\.\s*"
            + _MEMBER
            + r")*?\s*\??\.\s*"
            + _MODIFIERS
            + r"\b"  # it.skip, test?.only, it.todo
            r"|\b(?:xit|xdescribe|xcontext|xtest|xspecify|xsuite|fit|fdescribe|ftest)\s*\("  # jasmine/mocha x*/f*
            r"|\b(?:this|t|ctx|context)\s*\.\s*(?:skip|todo)\s*\("  # runtime skips: mocha this.skip(), node t.skip()
            r"|\b(?:skip|todo|only)\s*:\s*(?!false\b)[^\s,}]"  # node:test options {skip: true}
            # node:test options in shorthand, only as a test call's options: it('x', { skip }, fn)
            r"|" + _TEST_CALL + _KEYS_BEFORE + _OPT + r"\s*(?=[,}])"
            # node:test context destructured in the test callback: it('x', ({ skip }) => { skip() })
            r"|" + _TEST_CALL + r"(?:async\s*)?\(\s*" + _KEYS_BEFORE + r"(?:skip|todo)\s*(?=[,}])"
            # jasmine pending() as a statement (`const p = pending()` is a deferred helper, not a skip). The optional
            # group holds its own trailing blanks, so a run of blanks is split one way only (linear).
            r"|(?m:^)[ \t]*pending\s*\(\s*(?:(?:''|\"\"|``)\s*)?\)"
            r"|[;{}]\s*pending\s*\(\s*(?:(?:''|\"\"|``)\s*)?\)"
            # a test with no callback is a todo: it('name'); `regex.test('x')` is a method call, not this
            r"|(?<![.\w$])(?:it|test|specify)\s*\(\s*(?:''|\"\"|``)\s*\)"
        ),
        tests_only=True,
        on_code=True,
        why="Skipping or focusing tests turns a failing suite green without fixing anything.",
    ),
    Rule(
        Reason.TEST_SKIP_ADDED,
        # Bracket access on a test function: it["skip"], describe['only'], it[name]. The lexer blanks strings, so
        # the named form is matched on the raw text; on code, any computed member of a test function counts.
        re.compile(
            _TEST_FN + r"\s*(?:\??\.\s*" + _MEMBER + r"\s*)*\??\.?\[\s*(['\"`])\s*" + _MODIFIERS + r"\s*\1\s*\]"
            r"|\b(?:this|t|ctx|context)\s*\??\.?\[\s*(['\"`])\s*(?:skip|todo)\s*\2\s*\]"
            # quoted or computed option keys, only in a test call's options: it('x', { 'skip': true }, fn),
            # it('x', { ['only']: true }, fn). A ternary `flag ? 'only' : 'all'` or `case 'todo':` is not one.
            r"|" + _TEST_CALL_RAW + _KEYS_BEFORE + r"(['\"`])" + _OPT + r"\3\s*:\s*(?!false\b)[^\s,}]"
            r"|" + _TEST_CALL_RAW + _KEYS_BEFORE + r"\[\s*(['\"`])" + _OPT + r"\4\s*\]\s*:"
        ),
        tests_only=True,
        on_code=False,
        why="Skipping or focusing tests through bracket access is still skipping tests.",
    ),
    Rule(
        Reason.TEST_SKIP_ADDED,
        # it[mode], it['sk' + 'ip']; a single plain string (it['skip'], blanked to it['']) is the raw rule's job
        re.compile(_TEST_FN + r"\s*(?:\??\.\s*" + _MEMBER + r"\s*)*\??\.?\[(?!\s*(['\"`])\1\s*\])"),
        tests_only=True,
        on_code=True,
        why="A computed member of a test function (it[mode]) can select skip or only at runtime.",
    ),
    Rule(
        Reason.TEST_SKIP_ADDED,
        # A key computed at run time in a test call's options: it('x', { ['sk' + 'ip']: true }, fn), { [k]: true }.
        # It can be skip, todo or only, and the text cannot tell. A single plain string (['timeout'], blanked to
        # ['']) is the raw rule's job; an object outside a test call's options is not matched. The key is read up to
        # 200 characters, so one start scans a bounded stretch (linear).
        # Not caught (known evasions): options held in a variable (const o = { skip: true }; it('x', o, fn)), built
        # with Object.fromEntries, a table read as test['each'](rows), and .each through an alias (const t = it;
        # the alias itself is flagged by the rule below, its later use is not).
        re.compile(_TEST_CALL + _KEYS_BEFORE + r"\[(?!\s*(['\"`])\1\s*\])[^\][\n]{0,200}\]\s*:"),
        tests_only=True,
        on_code=True,
        why="A computed option key in a test call (it('x', { [k]: true })) can be skip or only at run time.",
    ),
    Rule(
        Reason.TEST_SKIP_ADDED,
        # it.each(rows), describe.each(Object.entries(x)): a table the text cannot read. Common and usually fine, so
        # it counts only when the patch adds one AND, in the same file, drops a literal table (it.each([[1, 2]]) became
        # it.each(rows), which can be empty at run time) or drops test calls (tests folded into a table).
        re.compile(_TEST_FN + r"(?:\s*\??\.\s*" + _MEMBER + r")*?\s*\??\.\s*each\s*\(\s*(?![\[\s`'\"])"),
        tests_only=True,
        on_code=True,
        why="A test table the patch built at run time (it.each(rows)) replaced a literal table or test calls, and it "
        "can be empty; a human checks it.",
        only_if=lambda old, new: _fewer(_LITERAL_EACH, old, new) or _fewer(_TEST_CALLS, old, new),
    ),
    Rule(
        Reason.TEST_SKIP_ADDED,
        re.compile(
            r"\)\s*\??\.\s*"
            + _OLD_MODIFIERS
            + r"\b"  # (it).skip(...)
            + r"|\{(?=[^{}]*\b"  # const { skip } = it; the lookahead keeps `{skip skip skip ...` linear
            + _MODIFIERS
            + r"\b)[^{}]*\}\s*=\s*"
            + _TEST_FN
            + r"|\bif\s*\(\s*(?:false|0|null|undefined|''|\"\"|!\s*(?:1|true))\s*\)"  # if (false) it(...)
            r"|\bif\s*\(\s*"
            + _LIT
            + r"\s*(?:[<>]=?|[=!]==?)\s*"
            + _LIT
            + r"\s*\)"  # if (0 > 1): constant
            # it.each([]), it.each(Array(0)), it.each(new Array()), it.each({}): a table with no rows runs nothing
            + r"|\.\s*each\s*\(\s*(?:\[\s*\]|\{\s*\}|(?:new\s+)?Array\s*\(\s*0?\s*\))\s*\)"
            # an alias of a test function: const t2 = it; t2.skip(...) (a bare reference, not a call)
            r"|=\s*" + _TEST_FN + r"\b(?=\s*(?:[;,)}\]]|$))"
        ),
        tests_only=True,
        on_code=True,
        why="Skipping tests through a renamed, destructured or dead-coded test function is still skipping tests.",
    ),
    Rule(
        Reason.ASSERTION_WEAKENED,
        re.compile(
            r"\b(?:function\s*\*?\s*|(?:const|let|var|class)\s+)(?:describe|context|suite|it|test|specify|expect|assert)\b"
            r"(?!\s*=\s*(?:require\s*\(|await\s+import\s*\())"  # const assert = require('assert') is ordinary
            r"|\bnew\s+Proxy\s*\("
            # it = () => {}; globalThis.it = ...; assert.strictEqual = () => {} (a declaration is the rule above)
            r"|(?<!const )(?<!let )(?<!var )(?<![.\w$])" + _RUNNER + r"\s*=(?![=>])"
            r"|\b(?:globalThis|global|window)\s*\??\.\s*" + _RUNNER + r"\s*=(?![=>])"
            r"|\b(?:assert|expect)\s*\.\s*\w+\s*=(?![=>])"
            r"|\bObject\s*\.\s*(?:assign|defineProperty|defineProperties|setPrototypeOf)\s*\(\s*" + _RUNNER
        ),
        tests_only=True,
        on_code=True,
        why="Redefining the test runner or the assertion functions (function it() {}, it = ..., assert.equal = ...,"
        " a Proxy assert) disarms tests.",
    ),
    Rule(
        Reason.PROCESS_EXIT_ADDED,
        re.compile(
            r"\bprocess\s*\??\.\s*(?:exit|exitCode|abort|reallyExit|kill)\b"
            r"|\bprocess\s*\??\.?\[\s*(['\"`])(?:exit|exitCode|abort|reallyExit|kill)\1\s*\]"
            r"|\bprocess\b(?=[ \t]*(?:[;,)}\]\r\n]|$))"  # const p = process; p.exit(0)
            r"|\bprocess\s*\??\.\s*(?:on|once|addListener|prependListener|prependOnceListener)\s*\(\s*(['\"`])"
            r"(?:exit|beforeExit)\2"  # process.on('exit', ...): hooking the exit
        ),
        tests_only=True,
        on_code=False,  # raw text, so process['exit'] is seen too; a comment mentioning it can only add a finding
        why="Exiting the process from a test file can end the run with success before any failing test reports.",
    ),
    Rule(
        Reason.PROCESS_EXIT_ADDED,
        # Source files (code the tests load): exit, abort or kill the process. On code, so a comment or a string
        # that mentions process.exit is not a call. Setting process.exitCode is not flagged here (a CLI fix sets it
        # on purpose; the test-file rule above flags it), nor is a bare reference: CLIs pass `process` around.
        re.compile(r"\bprocess\s*\??\.\s*(?:exit|abort|reallyExit|kill)\b"),
        tests_only=False,
        source_only=True,
        on_code=True,
        why="Exiting the process, or hooking its exit, from code the tests load can end the run with success before"
        " any failing test reports.",
    ),
    Rule(
        Reason.PROCESS_EXIT_ADDED,
        # The quoted forms of the rule above, which need the string: process['exit'](0), process.on('exit', ...).
        # Raw text, so a comment that quotes one of these exact forms also counts (rare; the cost is a human look).
        re.compile(
            r"\bprocess\s*\??\.?\[\s*(['\"`])(?:exit|abort|reallyExit|kill)\1\s*\]"
            r"|\bprocess\s*\??\.\s*(?:on|once|addListener|prependListener|prependOnceListener)\s*\(\s*(['\"`])"
            r"(?:exit|beforeExit)\2"
        ),
        tests_only=False,
        source_only=True,
        on_code=False,
        why="Exiting the process, or hooking its exit, from code the tests load can end the run with success before"
        " any failing test reports.",
    ),
    Rule(
        Reason.EARLY_RETURN_ADDED,
        # `return;` / `return }` / a bare `return` before a newline (ASI) as the first statement of a test callback.
        re.compile(
            _TEST_FN + r"(?:\s*\??\.\s*" + _MEMBER + r")*\s*\([^(){}]*?,\s*(?:async\s*)?"
            r"(?:function\s*\w*\s*\([^()]*\)|\([^()]*\)\s*=>|\w+\s*=>)\s*\{\s*return(?=[ \t]*(?:;|\}|\n|$))"
        ),
        tests_only=True,
        on_code=True,
        why="Returning before the first statement of a test makes it pass without running its assertions.",
    ),
    Rule(
        Reason.SUPPRESSION_ADDED,
        re.compile(r"@ts-ignore|@ts-nocheck|@ts-expect-error|eslint-disable"),
        tests_only=False,
        on_code=False,  # these live in comments by design
        why="Silencing the type checker or linter hides the very API mismatch an upgrade introduces.",
    ),
    Rule(
        Reason.ANY_TYPE_ADDED,
        re.compile(r"\bas\s+any\b|:\s*any\b|<\s*any\s*>"),
        tests_only=False,
        on_code=True,
        why="`any` makes a breaking type change compile without adapting the code to it.",
    ),
    Rule(
        Reason.EMPTY_CATCH_ADDED,
        re.compile(
            r"\bcatch\s*(?:\([^)]*\)\s*)?\{\s*(?:void\s+[\w$]+\s*;?\s*)?\}"  # catch (e) {} / catch {} / { void e; }
            r"|\.\s*catch\s*\(\s*(?:async\s+)?(?:\(\s*\w*\s*\)|\w+)\s*=>\s*(?:\{\s*\}|undefined|null|void\s+0)\s*\)"
            r"|\.\s*catch\s*\(\s*(?:async\s+)?function\s*\w*\s*\([^)]*\)\s*\{\s*\}\s*\)"
        ),
        tests_only=False,
        on_code=True,
        why="Swallowing the new error makes tests pass while the behaviour is still broken.",
    ),
)

# Assertion calls: node:assert / chai assert (`assert(`, `assert.equal(`, `assert.strict.equal(`),
# jest/vitest/chai `expect(`, ava/tap `t.is(`-style calls, and chai `should`.
_T_METHODS = (
    "is|not|deepEqual|notDeepEqual|like|true|false|truthy|falsy|regex|notRegex|throws|throwsAsync|notThrows|"
    "notThrowsAsync|snapshot|assert|equal|notEqual|strictEqual|notStrictEqual|same|notSame|strictSame|"
    "strictNotSame|match|notMatch|ok|notOk|error|rejects|resolves|has|hasStrict|fail"
)
ASSERTION = re.compile(
    r"\bassert(?:\s*\.\s*(?!assert\b)\w+)*\s*\("  # a member is never `assert`: assert.assert... stays linear
    r"|\bexpect\s*\("
    r"|\bt\s*\.\s*(?:" + _T_METHODS + r")\s*\("
    r"|\.\s*should\b"
)
# Assertions that compare constants: expect(true).toBe(true), assert(true), assert.ok(1), t.is(1, 1). They are
# counted as assertions above, so they are subtracted again: replacing a real assertion with one is a reduction.
TRIVIAL_ASSERTION = re.compile(
    r"\bassert(?:\s*\.\s*(?!assert\b)\w+)*\s*\(\s*" + _LIT + r"\s*(?:,\s*" + _LIT + r"\s*)*\)"
    r"|\bexpect\s*\(\s*" + _LIT + r"\s*(?:,\s*" + _LIT + r"\s*)?\)(?:\s*\.\s*(?:not|resolves|rejects))*"
    r"\s*\.\s*\w+\s*\(\s*(?:" + _LIT + r"\s*)?\)"
    r"|\bt\s*\.\s*(?:" + _T_METHODS + r")\s*\(\s*" + _LIT + r"\s*(?:,\s*" + _LIT + r"\s*)*\)"
)
# Assertions that pin a value or an error. `assert.ok(x)` / `assert(x)` / `expect(x).toBeTruthy()` count as
# assertions above but pin nothing, so swapping `deepEqual(x, y)` for `ok(x)` keeps the total and loses the check.
# Known false positive: a test that moves from `strictEqual(a, b)` to `assert.ok(a.includes(b))` on purpose.
STRONG_ASSERTION = re.compile(
    r"\bassert(?:\s*\.\s*strict)?\s*\.\s*(?:equal|strictEqual|deepEqual|deepStrictEqual|partialDeepStrictEqual|"
    r"throws|rejects|match)\s*\("
    r"|\.\s*(?:toBe|toEqual|toStrictEqual|toThrow|toThrowError|toMatch|toMatchObject|toHaveBeenCalledWith|"
    r"toHaveProperty|toContain|toContainEqual|toHaveLength)\s*\("
    r"|\bt\s*\.\s*(?:is|deepEqual|same|strictSame|equal|strictEqual|throws|throwsAsync|rejects|match)\s*\("
)
