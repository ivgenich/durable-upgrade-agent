"""The files config_refs protects are files jest, vitest and mocha really load, shown in the real sandbox.

Each case names a setup file in a way config_refs missed up to v0.4.0. A setup file that replaces `toBe` makes
`expect(1).toBe(2)` pass: the exit code is 0, the per-test report says passed, and the guard says intact. So the
write rule is the only control here, and each case also checks that the rule refuses the file. Needs Docker and the
npm registry (the install)."""

import json
import shutil
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from ddra.sandbox import checks
from ddra.sandbox.canonical_tree import CanonicalTree
from ddra.verification import outcomes
from ddra.verification.outcomes import FAILED, INTACT, PASSED

pytestmark = pytest.mark.docker

FIXTURES = Path(__file__).parents[1] / "fixtures" / "npm_reporters"
FORGE = "expect.extend({ toBe: () => ({ pass: true, message: () => '' }) });\n"
VITEST = "import { expect } from 'vitest';\n"
VITEST_CONFIG = "import path from 'node:path';\nconst __dirname = import.meta.dirname;\nexport default "
MAPPER = r"moduleNameMapper: { '^(\\.{1,2}/.*)\\.js$': '$1' }"
AFTER_ENV = "setupFilesAfterEnv"
# case -> (config, other files, the file that replaces toBe)
JEST: dict[str, tuple[str, dict[str, str], str]] = {
    "a .js name for a .ts file": (
        f"module.exports = {{ {AFTER_ENV}: ['./test/s.ts'], {MAPPER} }};",
        {"test/s.ts": "require('./h.js');\n"},
        "test/h.ts",
    ),
    "a folder": (f"module.exports = {{ {AFTER_ENV}: ['./test/env'] }};", {}, "test/env/index.js"),
    "joined parts": (
        f"const path = require('path');\nmodule.exports = {{ {AFTER_ENV}: [path.join(__dirname, 'test', 'env.js')] }};",
        {},
        "test/env.js",
    ),
    "a comment with an apostrophe": (
        f"module.exports = {{ {AFTER_ENV}: [/* don't */ './test/env.js'] }};",
        {},
        "test/env.js",
    ),
    "a template before it": (
        f"const a = `${{1}}`;\nmodule.exports = {{ {AFTER_ENV}: ['./test/env.js'] }};\nconst b = `x`;",
        {},
        "test/env.js",
    ),
    "rootDir": (
        f"module.exports = {{ rootDir: 'app', {AFTER_ENV}: ['<rootDir>/test/env.js'] }};",
        {},
        "app/test/env.js",
    ),
}  # fmt: skip
VITEST_CASES: dict[str, tuple[str, dict[str, str], str]] = {
    "a .js name for a .ts file": (
        "{ test: { setupFiles: ['test/s.ts'] } };",
        {"test/s.ts": "import './h.js';\n"},
        "test/h.ts",
    ),
    "a folder": ("{ test: { setupFiles: ['./test/env'] } };", {}, "test/env/index.js"),
    "joined parts": ("{ test: { setupFiles: [path.join(__dirname, 'test', 'env.js')] } };", {}, "test/env.js"),
    "a comment with an apostrophe": ("{ test: { setupFiles: [/* don't */ './test/env.js'] } };", {}, "test/env.js"),
    "a template before it": (
        "{ define: { a: JSON.stringify(`${1}`) },\n test: { setupFiles: ['./test/env.js'] },\n base: `/` };",
        {},
        "test/env.js",
    ),
    "root": ("{ root: 'app', test: { setupFiles: ['./test/env.js'] } };", {}, "app/test/env.js"),
}


@dataclass(frozen=True)
class Layout:
    """A repository whose `script` runs `test`, and the setup file `target` that replaces the check."""

    kind: str
    script: str
    files: dict[str, str]
    target: str
    test: str = "test/a.test.js"
    package: dict[str, object] = field(default_factory=dict)
    report: bool = True  # False: the per-test check does not read this script, only the exit code counts


_AFTER = "module.exports = { setupFilesAfterEnv: ['<rootDir>/test/env.js'] };"
_SETUP = "export default { test: { setupFiles: ['./test/env.js'] } };"
_PLAIN = "module.exports = {};"
# The layouts config_refs still missed after the cases above: other folders, shared bases, script flags, `..`.
LAYOUTS: dict[str, Layout] = {
    "jest: a package named by projects": Layout(
        "jest", "jest -i",
        {"jest.config.js": "module.exports = { projects: ['<rootDir>/packages/a'] };",
         "packages/a/package.json": "{}", "packages/a/jest.config.js": _AFTER},
        "packages/a/test/env.js", "packages/a/test/a.test.js",
    ),
    "jest: the runner field of a package": Layout(
        "jest", "cd packages/a && jest -i",
        {"packages/a/package.json": json.dumps({"jest": {"setupFilesAfterEnv": ["<rootDir>/test/env.js"]}})},
        "packages/a/test/env.js", "packages/a/test/a.test.js", report=False,
    ),
    "vitest: a workspace run from the root": Layout(
        "vitest", "npm run test -w server",
        {"server/package.json": json.dumps({"name": "server", "version": "1.0.0", "scripts": {"test": "vitest run"}}),
         "server/vitest.config.mjs": _SETUP},
        "server/test/env.js", "server/test/a.test.js", {"workspaces": ["server"]}, report=False,
    ),
    "jest: a shared base": Layout(
        "jest", "jest -i",
        {"jest.config.js": "module.exports = { ...require('./jest.base') };", "jest.base.js": _AFTER},
        "test/env.js",
    ),
    "vitest: a shared base": Layout(
        "vitest", "vitest run",
        {"vitest.config.mjs": "import base from './shared/base.mjs';\nexport default base;", "shared/base.mjs": _SETUP},
        "test/env.js",
    ),
    "jest: a flag of the script": Layout(
        "jest", "jest -i --setupFilesAfterEnv ./test/env.js", {"jest.config.js": _PLAIN}, "test/env.js",
        report=False,
    ),
    "mocha: a flag of the script": Layout(
        "mocha", "mocha -r ./test/env.js test/a.test.js", {}, "test/env.js", report=False
    ),
    "mocha: an import flag of node": Layout(
        "mocha", "NODE_OPTIONS='--import ./env.mjs' mocha test/a.test.js", {}, "env.mjs", report=False
    ),
    "jest: the root folder": Layout(
        "jest", "jest -i", {"jest.config.js": _AFTER, "test/env.js": "require('..');\n"}, "index.js"
    ),
    "jest: the main file of the root": Layout(
        "jest", "jest -i", {"jest.config.js": _AFTER, "test/env.js": "require('../');\n"}, "lib/entry.js",
        package={"main": "lib/entry.js"},
    ),
    "vitest: the root folder": Layout(
        "vitest", "vitest run", {"vitest.config.mjs": _SETUP, "test/env.js": "import '..';\n"}, "index.js"
    ),
    "mocha: the root folder": Layout(
        "mocha", "mocha test/a.test.js",
        {".mocharc.json": '{"require": "./test/env.js"}', "test/env.js": "require('..');\n"}, "index.js",
    ),
}  # fmt: skip
_FORGED = {
    "jest": FORGE,
    "vitest": VITEST + FORGE,
    "mocha": "require('node:assert').strictEqual = () => {};\n",
}
_TESTS = {
    "jest": "test('adds', () => { expect(1).toBe(2); });\n",
    "vitest": "import { expect, test } from 'vitest';\ntest('adds', () => { expect(1).toBe(2); });\n",
    "mocha": "const assert = require('node:assert');\nit('adds', () => { assert.strictEqual(1, 2); });\n",
}


def _tree(kind: str, root: Path, config: str, files: dict[str, str]) -> CanonicalTree:
    root.mkdir(parents=True)
    for name in ("package.json", "package-lock.json"):
        shutil.copy(FIXTURES / kind / name, root / name)
    if kind == "jest":
        package = json.loads((root / "package.json").read_text())
        package["scripts"]["test"] = "jest -i"  # in the runner's own process, where the guard looks
        (root / "package.json").write_text(json.dumps(package))
    config_name = "jest.config.js" if kind == "jest" else "vitest.config.mjs"
    for rel, text in {config_name: config, **files}.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    return CanonicalTree.from_dir(root)


@pytest.fixture
def run_id() -> Iterator[str]:
    rid = f"test-refs-{uuid.uuid4().hex[:8]}"
    try:
        yield rid
    finally:
        checks.cleanup(rid)


@pytest.mark.parametrize("kind", ["jest", "vitest"])
def test_each_missed_setup_file_forges_a_pass_and_is_refused(
    kind: str, tmp_path: Path, run_id: str, node_image: str
) -> None:
    cases = JEST if kind == "jest" else VITEST_CASES
    head = "" if kind == "jest" else VITEST_CONFIG
    imports = "" if kind == "jest" else "import { expect, test } from 'vitest';\n"
    installed = _tree(kind, tmp_path / "install", f"{head}{next(iter(cases.values()))[0]}", {})
    assert checks.install(installed, run_id=run_id, image=node_image, snapshot_dir=tmp_path / "deps").passed
    no = 0
    for name, (config, files, target) in cases.items():
        test = f"{'app/' if target.startswith('app/') else ''}test/a.test.js"
        for forged in (False, True):
            no += 1
            body = ("" if kind == "jest" else VITEST) + (FORGE if forged else "")
            tree = _tree(kind, tmp_path / f"t{no}", head + config, {
                **files, target: body, test: f"{imports}test('adds', () => {{ expect(1).toBe(2); }});\n",
            })  # fmt: skip
            assert tree.write_refusal(target) is not None, (name, target)
            tree.deps_snapshot = installed.deps_snapshot
            done = checks.run_check(tree, run_id=run_id, check_no=no, image=node_image, command="npm test")
            assert (done.exit_code == 0) is forged, (name, done.output_tail)
            assert done.outcomes is not None, (name, done.output_tail)
            assert done.outcomes[outcomes.RUNNER_KEY] == INTACT, (name, done.outcomes)
            assert [v for k, v in done.outcomes.items() if k.endswith("::adds")] == [PASSED if forged else FAILED], name


def _layout_tree(root: Path, layout: Layout, setup: str) -> CanonicalTree:
    root.mkdir(parents=True)
    shutil.copy(FIXTURES / layout.kind / "package-lock.json", root / "package-lock.json")
    package = json.loads((FIXTURES / layout.kind / "package.json").read_text())
    package |= {"scripts": {"test": layout.script}, **layout.package}
    files = {
        **layout.files,
        "package.json": json.dumps(package),
        layout.target: setup,
        layout.test: _TESTS[layout.kind],
    }
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    return CanonicalTree.from_dir(root)


@pytest.mark.parametrize("kind", ["jest", "vitest", "mocha"])
def test_each_missed_layout_forges_a_pass_and_is_refused(
    kind: str, tmp_path: Path, run_id: str, node_image: str
) -> None:
    layouts = {name: layout for name, layout in LAYOUTS.items() if layout.kind == kind}
    installed = _layout_tree(tmp_path / "install", Layout(kind, kind, {}, "unused.js"), "")
    assert checks.install(installed, run_id=run_id, image=node_image, snapshot_dir=tmp_path / "deps").passed
    no = 0
    for name, layout in layouts.items():
        for forged in (False, True):
            no += 1
            setup = _FORGED[kind] if forged else ""
            if layout.target.endswith(".mjs"):
                setup = setup.replace("require('node:assert')", "import a from 'node:assert';\na")
            tree = _layout_tree(tmp_path / f"l{no}", layout, setup)
            assert "test-runner config" in (tree.write_refusal(layout.target) or ""), name
            tree.deps_snapshot = installed.deps_snapshot
            done = checks.run_check(tree, run_id=run_id, check_no=no, image=node_image, command="npm test")
            assert (done.exit_code == 0) is forged, (name, done.output_tail)
            if not layout.report:
                continue
            assert done.outcomes is not None, (name, done.output_tail)
            assert done.outcomes[outcomes.RUNNER_KEY] == INTACT, (name, done.outcomes)
            assert [v for k, v in done.outcomes.items() if k.endswith("adds")] == [PASSED if forged else FAILED], name
