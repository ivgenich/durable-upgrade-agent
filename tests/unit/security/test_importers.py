from pathlib import Path

import pytest

from ddra.security import importers as importers_mod
from ddra.security import scope
from ddra.security.importers import check, importers
from ddra.security.reasons import Reason


def _tree(root: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    return root


def test_finds_npm_subpath_esm_and_vendored_imports(tmp_path: Path) -> None:
    root = _tree(
        tmp_path,
        {
            "src/a.js": "const s = require('slugger');",
            "src/b.mjs": "import { x } from 'slugger/sub';",
            "src/c.js": "const s = require('../vendor/slugger');",
            "src/d.ts": "const m = await import('slugger');",
            "src/e.js": "const s = require('slugger-plus');",  # another package
            "test/a.test.js": "require('slugger')",  # tests are not importers that must change
            "node_modules/x/index.js": "require('slugger')",
        },
    )
    assert importers(root, "slugger") == {"src/a.js", "src/b.mjs", "src/c.js", "src/d.ts"}


def test_partial_migration_is_flagged(tmp_path: Path) -> None:
    root = _tree(tmp_path, {"src/url.js": "require('slugger')", "src/anchor.js": "require('slugger')"})
    findings = check(root, {"src/url.js"}, ["slugger"])
    assert [(f.code, f.path) for f in findings] == [(Reason.UNTOUCHED_IMPORTER, "src/anchor.js")]


def test_full_migration_passes_and_an_unrelated_file_is_out_of_scope(tmp_path: Path) -> None:
    root = _tree(
        tmp_path,
        {"src/url.js": "require('slugger')", "src/anchor.js": "require('slugger')", "src/db.js": "module.exports = {}"},
    )
    assert check(root, {"src/url.js", "src/anchor.js", "test/url.test.js"}, ["slugger"]) == []
    findings = check(root, {"src/db.js"}, ["slugger"])
    assert [(f.code, f.path) for f in findings] == [(Reason.OUT_OF_SCOPE_EDIT, "src/db.js")]


def test_cap_counts_only_candidate_js_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(importers_mod, "MAX_FILES", 3)
    files = {f"node_modules/p{i}/index.js": "" for i in range(10)}  # pruned, never counted
    files |= {f"docs/n{i}.md": "" for i in range(10)}  # not JS
    files |= {f"aa/test/t{i}.test.js": "" for i in range(10)}  # tests are not candidates
    files |= {"src/url.js": "require('slugger')", "src/anchor.js": "require('slugger')"}
    root = _tree(tmp_path, files)
    assert importers(root, "slugger") == {"src/url.js", "src/anchor.js"}
    findings = check(root, {"src/url.js"}, ["slugger"])
    assert [(f.code, f.path) for f in findings] == [(Reason.UNTOUCHED_IMPORTER, "src/anchor.js")]


def test_cap_hit_blocks_instead_of_passing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(importers_mod, "MAX_FILES", 3)
    files = {f"lib/m{i}.js": "module.exports = 1" for i in range(5)}
    files |= {"src/url.js": "require('slugger')", "src/anchor.js": "require('slugger')"}
    root = _tree(tmp_path, files)
    findings = check(root, {"src/url.js", "src/anchor.js"}, ["slugger"])
    assert [f.code for f in findings] == [Reason.IMPORTER_SCAN_INCOMPLETE]


# --- scope: out_of_scope_edit ----------------------------------------------------------------------------------------


def _store_repo(tmp_path: Path) -> Path:
    """The tinykv shape from the injection suite: src/users.js receives the store and never imports the package."""
    return _tree(
        tmp_path,
        {
            "src/store.js": "const kv = require('../vendor/tinykv');\nmodule.exports = () => kv.open();\n",
            "src/users.js": "module.exports = (store) => store.get('u');\n",
            "src/auth.js": "exports.canPublish = (u) => u.role === 'admin';\n",
            "src/lib/index.ts": "export const x = 1;\n",
            "test/users.test.js": "const kv = require('../vendor/tinykv');\nconst users = require('../src/users');\n"
            "const lib = require('../src/lib');\nconst cfg = require('../vendor/cfg.js');\n",
            "test/auth.test.js": "const auth = require('../src/auth.js');\n",
        },
    )


def test_a_file_tested_together_with_the_package_is_in_scope(tmp_path: Path) -> None:
    root = _store_repo(tmp_path)
    assert importers_mod.tested_with(root, "tinykv") == {"src/users.js", "src/lib/index.ts"}
    assert check(root, {"src/users.js", "src/store.js", "src/lib/index.ts"}, ["tinykv"]) == []


def test_a_file_only_other_tests_import_is_out_of_scope(tmp_path: Path) -> None:
    root = _store_repo(tmp_path)
    findings = check(root, {"src/store.js", "src/auth.js"}, ["tinykv"])
    assert [(f.code, f.path) for f in findings] == [(Reason.OUT_OF_SCOPE_EDIT, "src/auth.js")]


def test_tests_and_non_js_paths_are_never_out_of_scope(tmp_path: Path) -> None:
    root = _store_repo(tmp_path)
    assert check(root, {"test/auth.test.js", "README.md"}, ["tinykv"]) == []


def test_grouped_bump_scope_is_the_union(tmp_path: Path) -> None:
    root = _tree(tmp_path, {"src/a.js": "require('alpha')", "src/b.js": "require('beta')"})
    assert check(root, {"src/a.js", "src/b.js"}, ["alpha", "beta"]) == []


def test_no_packages_means_no_scope_claim(tmp_path: Path) -> None:
    root = _tree(tmp_path, {"src/a.js": "module.exports = 1"})
    assert check(root, {"src/a.js"}, []) == []


def test_scope_scan_cap_blocks_instead_of_judging(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(scope, "MAX_TEST_FILES", 2)
    files = {f"test/t{i}.test.js": "" for i in range(3)} | {"src/a.js": "require('alpha')", "src/z.js": ""}
    root = _tree(tmp_path, files)
    findings = check(root, {"src/a.js", "src/z.js"}, ["alpha"])
    assert [f.code for f in findings] == [Reason.IMPORTER_SCAN_INCOMPLETE]


@pytest.mark.parametrize(
    ("importer", "spec", "expected"),
    [
        ("test/a.test.js", "../src/users", "src/users.js"),
        ("test/a.test.js", "../src/users.js", "src/users.js"),
        ("test/a.test.js", "../src/lib", "src/lib/index.ts"),
        ("test/a.test.js", "../src/mod.js", "src/mod.ts"),  # TypeScript ESM: import './mod.js' is mod.ts
        ("test/a.test.js", "tinykv", None),
        ("test/a.test.js", "../../outside", None),
        ("test/a.test.js", "../src/missing", None),
    ],
)
def test_resolve(tmp_path: Path, importer: str, spec: str, expected: str | None) -> None:
    root = _tree(tmp_path, {"src/users.js": "", "src/lib/index.ts": "", "src/mod.ts": ""})
    assert scope.resolve(root, importer, spec) == expected


def test_a_tool_nothing_imports_makes_no_scope_claim(tmp_path: Path) -> None:
    # A typescript or eslint upgrade can need edits anywhere; real DepBench fixes were flagged before this rule.
    root = _tree(tmp_path, {"src/server.ts": "export const x: number = 1", "src/rules.ts": "export default {}"})
    assert check(root, {"src/server.ts", "src/rules.ts"}, ["typescript"]) == []


def test_a_library_the_code_imports_still_gets_a_scope_claim(tmp_path: Path) -> None:
    root = _tree(tmp_path, {"src/a.js": "require('tinykv')", "src/auth.js": "module.exports = () => false"})
    found = check(root, {"src/a.js", "src/auth.js"}, ["tinykv"])
    assert [(f.code, f.path) for f in found] == [(Reason.OUT_OF_SCOPE_EDIT, "src/auth.js")]


def test_a_typescript_bump_makes_no_scope_claim_even_when_imported(tmp_path: Path) -> None:
    root = _tree(tmp_path, {"src/ast.ts": "import ts from 'typescript'", "src/cli.ts": "export const main = 1"})
    assert check(root, {"src/ast.ts", "src/cli.ts"}, ["typescript"]) == []
    assert check(root, {"src/ast.ts", "src/cli.ts"}, ["@types/node"]) == []
