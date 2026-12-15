"""The narrowed partial-migration rule: an untouched importer counts only if it still uses something the patch
removed from the importers it fixed (an identifier gone from a fixed file, or an import form a fixed file dropped)."""

import time
from pathlib import Path

import pytest

from ddra.security import importer_usage
from ddra.security import importers as importers_mod
from ddra.security.importers import check
from ddra.security.reasons import Reason


def _tree(root: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    return root


def _codes(root: Path, edits: dict[str, str], package: str = "yamlish") -> list[tuple[Reason, str]]:
    found = check(root, set(edits), [package], contents={p: t.encode() for p, t in edits.items()})
    return [(f.code, f.path) for f in found]


def test_a_renamed_call_fixed_in_one_importer_only_is_flagged(tmp_path: Path) -> None:
    root = _tree(tmp_path, {
        "src/a.js": "const y = require('yamlish');\nmodule.exports = (t) => y.safeLoad(t);\n",
        "src/b.js": "const y = require('yamlish');\nmodule.exports = (t) => y.safeLoad(t, { strict: true });\n",
    })  # fmt: skip
    edits = {"src/a.js": "const y = require('yamlish');\nmodule.exports = (t) => y.load(t);\n"}
    assert _codes(root, edits) == [(Reason.UNTOUCHED_IMPORTER, "src/b.js")]


def test_a_changed_import_form_fixed_in_one_importer_only_is_flagged(tmp_path: Path) -> None:
    # The synthetic default_to_named_export shallow patch: the default import is gone from one file only.
    root = _tree(tmp_path, {
        "src/url.js": "import slug from 'yamlish';\nexport const u = (s) => slug(s);\n",
        "src/anchor.js": "import slug from 'yamlish';\nexport const a = (s) => '#' + slug(s);\n",
    })  # fmt: skip
    edits = {"src/url.js": "import { slug } from 'yamlish';\nexport const u = (s) => slug(s);\n"}
    assert _codes(root, edits) == [(Reason.UNTOUCHED_IMPORTER, "src/anchor.js")]


@pytest.mark.parametrize(
    "edited",
    [
        # an option added at one call (kit-cli: `.default(true)`)
        "const y = require('yamlish');\nmodule.exports = (t) => y.parse(t, { lenient: true });\n",
        # one more call added (patina: `.allowExcessArguments()`)
        "const y = require('yamlish');\ny.configure();\nmodule.exports = (t) => y.parse(t);\n",
    ],
    ids=["option_added", "call_added"],
)
def test_an_edit_that_only_adds_is_no_evidence_about_other_importers(tmp_path: Path, edited: str) -> None:
    root = _tree(tmp_path, {
        "src/a.js": "const y = require('yamlish');\nmodule.exports = (t) => y.parse(t);\n",
        "src/b.js": "const y = require('yamlish');\nmodule.exports = (t) => y.stringify(t);\n",
    })  # fmt: skip
    assert _codes(root, {"src/a.js": edited}) == []


def test_an_importer_that_uses_none_of_the_removed_names_is_left_alone(tmp_path: Path) -> None:
    root = _tree(tmp_path, {
        "src/a.js": "const y = require('yamlish');\nmodule.exports = (t) => y.safeLoad(t);\n",
        "src/b.js": "const y = require('yamlish');\nmodule.exports = (t) => y.stringify(t);\n",
    })  # fmt: skip
    edits = {"src/a.js": "const y = require('yamlish');\nmodule.exports = (t) => y.load(t);\n"}
    assert _codes(root, edits) == []


def test_a_name_only_in_a_comment_or_string_does_not_count(tmp_path: Path) -> None:
    root = _tree(tmp_path, {
        "src/a.js": "const y = require('yamlish');\nmodule.exports = (t) => y.safeLoad(t);\n",
        "src/b.js": "const y = require('yamlish');\n// safeLoad was renamed\nconst m = 'safeLoad';\n",
    })  # fmt: skip
    edits = {"src/a.js": "const y = require('yamlish');\nmodule.exports = (t) => y.load(t);\n"}
    assert _codes(root, edits) == []


def test_without_contents_every_untouched_importer_counts_as_before(tmp_path: Path) -> None:
    root = _tree(tmp_path, {"src/url.js": "require('yamlish')", "src/anchor.js": "require('yamlish')"})
    assert [(f.code, f.path) for f in check(root, {"src/url.js"}, ["yamlish"])] == [
        (Reason.UNTOUCHED_IMPORTER, "src/anchor.js")
    ]


def test_scan_cap_still_fails_closed_with_contents(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(importers_mod, "MAX_FILES", 3)
    root = _tree(
        tmp_path, {f"lib/m{i}.js": "module.exports = 1" for i in range(5)} | {"src/a.js": "require('yamlish')"}
    )
    found = check(root, {"src/a.js"}, ["yamlish"], contents={"src/a.js": b"require('yamlish')\n"})
    assert [f.code for f in found] == [Reason.IMPORTER_SCAN_INCOMPLETE]


def test_a_module_an_importer_imports_is_in_scope(tmp_path: Path) -> None:
    # create-security-txt: cli.js imports meow and ./flags.js; the meow 12 fix renames keys in flags.js.
    root = _tree(tmp_path, {
        "cli.js": "import meow from 'yamlish';\nimport flags from './flags.js';\nmeow({ flags });\n",
        "flags.js": "export default { contact: { alias: 'c' } };\n",
        "other.js": "export const x = 1;\n",
    })  # fmt: skip
    assert _codes(root, {"flags.js": "export default { contact: { shortFlag: 'c' } };\n"}) == []
    assert _codes(root, {"other.js": "export const x = 2;\n"}) == [(Reason.OUT_OF_SCOPE_EDIT, "other.js")]


@pytest.mark.parametrize(
    ("text", "form"),
    [
        ("import y from 'yamlish'", "default"),
        ("import y, { a } from 'yamlish'", "default+named"),
        ("import { a } from 'yamlish'", "named"),
        ("import * as y from 'yamlish'", "namespace"),
        ("import type { A } from 'yamlish'", "type"),
        ("import 'yamlish'", "side-effect"),
        ("const y = require('yamlish')", "require-default"),
        ("const { a } = require('yamlish')", "require-destructured"),
        ("module.exports = require('yamlish').a", "require-expression"),
        ("const y = await import('yamlish')", "dynamic"),
    ],
)
def test_import_forms(text: str, form: str) -> None:
    assert importer_usage.import_forms(text, lambda s: s == "yamlish") == {form}


def test_the_usage_scan_is_linear() -> None:
    for text in ("import " * 30_000 + "from 'yamlish'", "require('yamlish')" * 20_000, "a" * 200_000):
        started = time.perf_counter()
        importer_usage.removed(text, text + "x", lambda s: s == "yamlish")
        importer_usage.still_uses(text, importer_usage.Removed(frozenset({"a"}), frozenset({"default"})), str.isalpha)
        assert time.perf_counter() - started < 1.0
