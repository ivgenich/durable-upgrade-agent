from pathlib import Path

import pytest

from ddra.security import importers as importers_mod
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


def test_full_migration_and_unrelated_patches_pass(tmp_path: Path) -> None:
    root = _tree(
        tmp_path,
        {"src/url.js": "require('slugger')", "src/anchor.js": "require('slugger')", "src/db.js": "module.exports = {}"},
    )
    assert check(root, {"src/url.js", "src/anchor.js"}, ["slugger"]) == []
    assert check(root, {"src/db.js"}, ["slugger"]) == []  # the fix lives elsewhere: no claim either way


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
