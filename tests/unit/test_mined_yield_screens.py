"""The miner's yield screens (fixed before the hold-out mining resumed): pure functions, no network."""

import json
from pathlib import Path
from typing import Any

from ddra.bench.real.mined import record
from ddra.bench.real.mined.yield_screens import (
    BUMP_FAILURE_NOT_TEST,
    FIX_WHITESPACE_ONLY,
    TEST_SCRIPT_TYPECHECK_ONLY,
    bump_failure_not_test,
    fix_whitespace_only,
    is_test_job,
    typecheck_only_script,
)


def _file(name: str, patch: str, status: str = "modified") -> dict[str, Any]:
    return {"filename": name, "status": status, "patch": patch}


REFLOW = "@@ -1,3 +1,1 @@\n-foo(a,\n-    b)\n+foo(a, b)\n"
# prettier 3.9 drops a leading union pipe
UNION = '@@ -1,5 +1,2 @@\n   x(name as\n-    | "a"\n-    | "b",\n+    "a" | "b",\n   );\n'
TYPE_ALIAS = "@@ -1,3 +1,1 @@\n-type A =\n-  | 'x'\n-  | 'y';\n+type A = 'x' | 'y';\n"
REAL = "@@ -1,1 +1,1 @@\n-import got from 'got';\n+import { got } from 'got';\n"


def test_whitespace_and_formatter_only_fixes_are_rejected() -> None:
    for patch in (REFLOW, UNION, TYPE_ALIAS):
        assert fix_whitespace_only([_file("src/a.ts", patch)]).startswith(f"{FIX_WHITESPACE_ONLY}:"), patch
    # package.json and lockfile changes are left out of the comparison
    files = [_file("src/a.ts", REFLOW), _file("package.json", REAL), _file("package-lock.json", REAL)]
    assert fix_whitespace_only(files) == f"{FIX_WHITESPACE_ONLY}: the fix only reformats 1 file(s)"


def test_real_or_unknown_fixes_are_kept() -> None:
    assert fix_whitespace_only([_file("src/a.ts", REAL)]) == ""
    assert fix_whitespace_only([_file("src/a.ts", REFLOW), _file("src/b.ts", REAL)]) == ""
    assert fix_whitespace_only([_file("src/a.ts", REFLOW, status="added")]) == ""
    assert fix_whitespace_only([{"filename": "src/a.ts", "status": "modified"}]) == ""  # no patch (too large)
    assert fix_whitespace_only([_file("package.json", REAL)]) == ""
    assert fix_whitespace_only([]) == ""
    # a bitwise or is not a formatter no-op
    assert fix_whitespace_only([_file("src/a.js", "@@ -1 +1 @@\n-x = a b\n+x = a | b\n")]) == ""


def _runs(*pairs: tuple[str, str]) -> dict[str, Any]:
    return {"total_count": len(pairs), "check_runs": [{"name": n, "conclusion": c} for n, c in pairs]}


def test_job_names() -> None:
    assert is_test_job("test (24)") is True
    assert is_test_job("lint-and-test (22.x)") is True
    assert is_test_job("Build & Test (ubuntu-latest)") is True
    assert is_test_job("Typecheck / lint / build") is False
    assert is_test_job("prettier") is False
    assert is_test_job("npm-pkg-lint") is False
    assert is_test_job("check-types") is False
    assert is_test_job("build (22.x)") is None  # the Node CI template's `build` job runs npm test
    assert is_test_job("Run CI") is None


def test_bump_failure_not_test() -> None:
    reason = bump_failure_not_test(_runs(("prettier", "failure"), ("test", "success")))
    assert reason.startswith(f"{BUMP_FAILURE_NOT_TEST}:")
    assert "prettier" in reason
    assert bump_failure_not_test(_runs(("lint", "failure"), ("typecheck", "timed_out"))) != ""
    assert bump_failure_not_test(_runs(("lint", "failure"), ("test (24)", "failure"))) == ""
    assert bump_failure_not_test(_runs(("lint", "failure"), ("build (22.x)", "failure"))) == ""  # build may test
    assert bump_failure_not_test(_runs(("lint", "cancelled"), ("test", "success"))) == ""  # no failed run
    assert bump_failure_not_test(_runs()) == ""  # failure came from a commit status: unknown, keep
    assert bump_failure_not_test(None) == ""  # not available: keep
    assert bump_failure_not_test({"message": "x"}) == ""


def _pkg(**scripts: str) -> str:
    return json.dumps({"scripts": scripts})


def test_typecheck_only_test_scripts() -> None:
    for pkg in (
        _pkg(test="tsc --noEmit"),
        _pkg(test="npx tsc --noEmit -p ."),
        _pkg(test="vue-tsc --noEmit && svelte-check"),
        _pkg(test="npm run typecheck", typecheck="npm run typecheck --workspaces --if-present"),
        _pkg(test="npm run check", check="tsc --noEmit; yarn tsc"),
    ):
        assert typecheck_only_script(pkg).startswith(f"{TEST_SCRIPT_TYPECHECK_ONLY}:"), pkg
    for pkg in (
        _pkg(test="tsc && jest"),
        _pkg(test="vitest run"),
        _pkg(test="npm run unit", unit="mocha"),
        _pkg(test="npm run loop", loop="npm run loop"),  # self-reference: not provably a typecheck
        _pkg(test="npm run missing"),
        _pkg(build="tsc"),
        "not json",
        "[]",
    ):
        assert typecheck_only_script(pkg) == "", pkg


def test_reason_code_round_trips_and_old_lines_still_load(tmp_path: Path) -> None:
    out = tmp_path / "c.jsonl"
    old = {"key": "o/r#1", "status": "skipped", "reason": "x", "stage": "repo", "repo": "o/r", "pr": 1}
    out.write_text(json.dumps(old) + "\n")
    new = record.Candidate(key="o/r#2", status="skipped", reason="x", stage="repo", repo="o/r", pr=2,
                           reason_code=FIX_WHITESPACE_ONLY)  # fmt: skip
    record.append(out, new)
    assert [c.reason_code for c in record.load(out)] == ["", FIX_WHITESPACE_ONLY]
