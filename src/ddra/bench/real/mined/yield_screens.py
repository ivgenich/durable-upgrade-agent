"""Yield screens, fixed before the hold-out mining resumed (2026-12-15): rules that drop PRs whose case would fail
validation because the tests already pass on the bump. Pure functions over REST data; each returns a reason or "".

- fix_whitespace_only: every change the human fix makes outside package.json and lockfiles is formatting only:
  removed and added patch lines are equal once all whitespace is taken out and two formatter no-ops are undone
  (a leading `|`/`&` in a type union or intersection, a trailing comma before a closing bracket), e.g. a prettier
  reformat.
- bump_failure_not_test: every failed check run on the bump commit is a lint, format or typecheck job by name.
  Without failed check runs to read (none listed, or the failure came from a commit status) the PR is kept.
- test_script_typecheck_only: the `test` script (following `npm run x` / `yarn x` to other scripts) only runs a
  typechecker (tsc, vue-tsc, svelte-check) or a script named as one (`typecheck`, `type-check`, `check-types`), so
  `npm test` cannot see a runtime break.
"""

import json
import re
import shlex
from collections.abc import Callable
from pathlib import PurePosixPath
from typing import Any

from ddra.bench.real.scope import MANIFEST_NAMES

FIX_WHITESPACE_ONLY = "fix_whitespace_only"
BUMP_FAILURE_NOT_TEST = "bump_failure_not_test"
TEST_SCRIPT_TYPECHECK_ONLY = "test_script_typecheck_only"

_WS = re.compile(r"\s+")
# Only a TypeScript leading union/intersection member can follow these (`type A =\n  | x`, `y as\n  | z`).
_LEADING_OP = re.compile(r"((?:[=(<:,]|\b(?:as|satisfies|extends|keyof))\s*)[|&](?![|&=])")
_TRAILING_COMMA = re.compile(r",(?=[)\]}>])")


def _normal(text: str) -> str:
    text = _LEADING_OP.sub(r"\1", text)
    return _TRAILING_COMMA.sub("", _WS.sub("", text))


def _sides(patch: str) -> tuple[str, str]:
    """(old text, new text) of a unified diff patch (context lines on both sides), normalized (module docstring)."""
    old: list[str] = []
    new: list[str] = []
    for line in patch.splitlines():
        if line.startswith("@@"):
            old.append("\n@@\n")
            new.append("\n@@\n")
        elif line.startswith("-"):
            old.append(line[1:])
        elif line.startswith("+"):
            new.append(line[1:])
        elif line.startswith(" "):
            old.append(line[1:])
            new.append(line[1:])
    return _normal("\n".join(old)), _normal("\n".join(new))


def fix_whitespace_only(fix_files: list[dict[str, Any]]) -> str:
    """Why the fix only reformats ("" if it does more, or if a file has no patch to compare)."""
    files = [f for f in fix_files if PurePosixPath(str(f.get("filename", ""))).name not in MANIFEST_NAMES]
    if not files:
        return ""
    for f in files:
        patch = f.get("patch")
        if f.get("status") not in ("modified", "changed") or not isinstance(patch, str) or not patch:
            return ""  # an added file, or a patch GitHub left out (binary or too large): not provably whitespace
        removed, added = _sides(patch)
        if removed != added:
            return ""
    return f"{FIX_WHITESPACE_ONLY}: the fix only reformats {len(files)} file(s)"


_TEST_WORDS = frozenset({"test", "tests", "testing", "spec", "specs", "jest", "vitest", "mocha", "ava", "tap", "unit",
                         "e2e", "integration", "coverage"})  # fmt: skip
_NON_TEST_WORDS = frozenset({
    "lint", "linting", "linter", "eslint", "tslint", "biome", "stylelint", "markdownlint", "prettier", "format",
    "formatting", "fmt", "typecheck", "typechecking", "types", "tsc", "spellcheck", "cspell", "commitlint", "publint",
    "knip", "depcheck",
})  # fmt: skip
_COMPOUND_NON_TEST = re.compile(r"type[-_ ]?check|check[-_ :]?types|pkg[-_ ]?lint|code[-_ ]?style")
FAILED_CONCLUSIONS = frozenset({"failure", "timed_out", "startup_failure"})


def is_test_job(name: str) -> bool | None:
    """True for a test job, False for a lint/format/typecheck job, None when the name does not say."""
    low = name.casefold()
    words = set(re.split(r"[^a-z0-9]+", low))
    if words & _TEST_WORDS:
        return True
    if words & _NON_TEST_WORDS or _COMPOUND_NON_TEST.search(low):
        return False
    return None


def bump_failure_not_test(check_runs: Any, is_test: Callable[[str], bool | None] = is_test_job) -> str:
    """Why the bump's failure is not a test failure ("" if it may be, or the check runs do not say)."""
    runs = check_runs.get("check_runs") if isinstance(check_runs, dict) else None
    if not isinstance(runs, list):
        return ""
    failed = sorted({str(r.get("name", "")) for r in runs if isinstance(r, dict) and r.get("conclusion") in
                     FAILED_CONCLUSIONS})  # fmt: skip
    if not failed or any(is_test(n) is not False for n in failed):
        return ""
    return f"{BUMP_FAILURE_NOT_TEST}: only non-test checks failed on the bump: {failed[:4]}"[:300]


_TYPECHECKERS = frozenset({"tsc", "vue-tsc", "svelte-check"})
_RUNNERS = frozenset({"npx", "pnpm", "yarn", "bunx"})  # `npx tsc`, `yarn tsc`
_RUN = (["npm", "run"], ["npm", "run-script"], ["yarn", "run"], ["pnpm", "run"])
_TYPECHECK_SCRIPT = re.compile(r"type[-_:]?check|check[-_:]?types|types?:check|tsc")
_SEPARATORS = re.compile(r"&&|\|\||;")
_MAX_DEPTH = 4


def _script_name(argv: list[str], scripts: dict[str, Any]) -> str | None:
    """The script a step runs (`npm run x`, `yarn x`), None when the step is not a script call."""
    if argv[:2] in _RUN and len(argv) >= 3:
        return argv[2]
    if argv[0] == "yarn" and len(argv) >= 2 and argv[1] in scripts:
        return argv[1]
    return None


def _only_typecheck(command: str, scripts: dict[str, Any], depth: int) -> bool:
    """True when every step of `command` is a typechecker, a script named as a typecheck, or a script that only
    runs those."""
    steps = [s.strip() for s in _SEPARATORS.split(command) if s.strip()]
    if not steps or depth > _MAX_DEPTH:
        return False
    for step in steps:
        try:
            argv = shlex.split(step)
        except ValueError:
            return False
        if not argv:
            return False
        if (name := _script_name(argv, scripts)) is not None:
            if _TYPECHECK_SCRIPT.fullmatch(name.casefold()):
                continue  # named as a typecheck (it may fan out to workspaces whose scripts are not read)
            target = scripts.get(name)
            if not isinstance(target, str) or not _only_typecheck(target, scripts, depth + 1):
                return False
            continue
        while argv and argv[0] in _RUNNERS:
            argv = argv[1:]
        if not argv or PurePosixPath(argv[0]).name not in _TYPECHECKERS:
            return False
    return True


def typecheck_only_script(package_json: str) -> str:
    """Why the `test` script is only a typecheck ("" if it runs anything else)."""
    try:
        data = json.loads(package_json)
    except json.JSONDecodeError:
        return ""
    scripts = data.get("scripts") if isinstance(data, dict) else None
    if not isinstance(scripts, dict) or not isinstance(test := scripts.get("test"), str):
        return ""
    if not _only_typecheck(test, scripts, 0):
        return ""
    return f"{TEST_SCRIPT_TYPECHECK_ONLY}: the test script only typechecks: {test[:100]!r}"
