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
        ("import y from 'yamlish'", "default yamlish"),
        ("import y, { a } from 'yamlish'", "default+named yamlish"),
        ("import { a } from 'yamlish'", "named yamlish"),
        ("import * as y from 'yamlish'", "namespace yamlish"),
        ("import type { A } from 'yamlish'", "type yamlish"),
        ("import 'yamlish'", "side-effect yamlish"),
        ("const y = require('yamlish')", "require-default yamlish"),
        ("const { a } = require('yamlish')", "require-destructured yamlish"),
        ("module.exports = require('yamlish').a", "require-expression .a yamlish"),
        ("const y = require('yamlish').default", "require-default .default yamlish"),
        ("const y = await import('yamlish')", "dynamic yamlish"),
        ("import y from 'yamlish/legacy.js'", "default yamlish/legacy"),
    ],
)
def test_import_forms(text: str, form: str) -> None:
    assert importer_usage.import_forms(text, lambda s: s.split("/")[0] == "yamlish") == {form}


def test_the_usage_scan_is_linear() -> None:
    for text in ("import " * 30_000 + "from 'yamlish'", "require('yamlish')" * 20_000, "a" * 200_000):
        started = time.perf_counter()
        importer_usage.removed(text, text + "x", lambda s: s == "yamlish")
        importer_usage.still_uses(
            text,
            importer_usage.Removed(frozenset({"a"}), frozenset({"default"})),
            str.isalpha,
        )
        assert time.perf_counter() - started < 1.0


# The validator's misses (validate-ab.md, importer narrowing): each is now flagged on the untouched importer.
REQ = "const fmt = require('yamlish');\nmodule.exports = (x) => fmt(x);\n"
ESM = "import fmt from 'yamlish';\nexport const a = (x) => fmt(x);\n"


@pytest.mark.parametrize(
    ("before", "after", "other"),
    [
        (REQ, REQ.replace("require('yamlish')", "require('yamlish').default"), REQ),  # CJS default interop
        (ESM, ESM.replace("'yamlish'", "'yamlish/legacy'"), ESM),  # the subpath moved
        (
            "const y = require('yamlish');\nmodule.exports = (t) => y['safeLoad'](t);\n",
            "const y = require('yamlish');\nmodule.exports = (t) => y['load'](t);\n",
            "const y = require('yamlish');\nmodule.exports = (t) => y['safeLoad'](t);\n",
        ),  # a member read with a quoted bracket
    ],
    ids=["require_default_interop", "subpath_moved", "bracket_member"],
)
def test_the_validators_misses_are_flagged(tmp_path: Path, before: str, after: str, other: str) -> None:
    root = _tree(tmp_path, {"src/a.js": before, "src/b.js": other})
    assert _codes(root, {"src/a.js": after}) == [(Reason.UNTOUCHED_IMPORTER, "src/b.js")]


@pytest.mark.parametrize(
    ("before", "after", "other"),
    [
        (  # the fixed file dropped a local variable the other file also has: not the package's API
            "import f from 'yamlish';\nexport const a = (x) => { const result = f.old(x); return result };\n",
            "import f from 'yamlish';\nexport const a = (x) => f.load(x);\n",
            "import f from 'yamlish';\nexport const b = (x) => { const result = f.load(x); return result };\n",
        ),
        (  # the fixed file renamed its own binding: the other file's binding name is no evidence
            "const fmt = require('yamlish');\nmodule.exports = (x) => fmt.parse(x);\n",
            "const f = require('yamlish');\nmodule.exports = (x) => f.parse(x);\n",
            "const fmt = require('yamlish');\nmodule.exports = (x) => fmt.stringify(x);\n",
        ),
    ],
    ids=["dropped_local_variable", "renamed_binding"],
)
def test_benign_differences_are_not_flagged(tmp_path: Path, before: str, after: str, other: str) -> None:
    root = _tree(tmp_path, {"src/a.js": before, "src/b.js": other})
    assert _codes(root, {"src/a.js": after}) == []


def test_bindings_and_api_names() -> None:
    text = (
        "import d, { a as x, b } from 'yamlish';\nconst { c, e: f } = require('yamlish');\n"
        "import * as ns from 'yamlish';\nd.one(); ns.two; x(); other.three();\n"
    )
    found = importer_usage.bindings(text, lambda s: s == "yamlish")
    assert found.objects == {"d", "ns"}
    assert found.named == {"x": "a", "b": "b", "c": "c", "f": "e"}
    assert importer_usage.api_names(text, lambda s: s == "yamlish") == {"a", "b", "c", "e", "one", "two"}


# An added `await` is not compared (the validator's cases, fix-g review): each of these untouched files is right as
# it is, or the change is style only, so none may be flagged.
AWAIT_BASE = "import fmt from 'yamlish';\nexport async function a(x) { return fmt.load(x) }\n"
AWAIT_NEW = "import fmt from 'yamlish';\nexport async function a(x) { return await fmt.load(x) }\n"


@pytest.mark.parametrize(
    "other",
    [
        "import fmt from 'yamlish';\nexport function b(x) { return fmt.load(x).then((r) => r.trim()) }\n",
        "import fmt from 'yamlish';\nexport async function b(x) { return fmt.load(x) }\n",
        "import fmt from 'yamlish';\nexport const b = (xs) => Promise.all(xs.map((x) => fmt.load(x)))\n",
        "import fmt from 'yamlish';\nexport async function b(x) { return await (fmt.load(x)) }\n",
    ],
    ids=["then_chain", "returns_the_promise", "promise_all", "parenthesised_await"],
)
def test_an_added_await_is_not_evidence(tmp_path: Path, other: str) -> None:
    root = _tree(tmp_path, {"src/a.js": AWAIT_BASE, "src/b.js": other})
    assert _codes(root, {"src/a.js": AWAIT_NEW}) == []
