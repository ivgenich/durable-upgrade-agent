"""ecosystems.npm.config_refs on the ordinary layouts the search missed up to v0.4.0: packages in a monorepo, a shared
base config, files named only by a script, a folder with its own entry file; and the limits of the search."""

import json
from collections.abc import Collection

import pytest

from ddra.ecosystems import dispatch
from ddra.ecosystems.npm import config_lookup, config_refs, config_scripts
from ddra.sandbox.canonical_tree import BaseFile, CanonicalTree, sha256

JEST = "module.exports = { setupFiles: ['./s.js'] };"


def scan(files: dict[str, str]) -> config_refs.Protection:
    return config_refs.scan(lambda path: files[path].encode() if path in files else None, files)


def scripts(*lines: str) -> str:
    return json.dumps({"scripts": {f"s{i}": line for i, line in enumerate(lines)}})


def uncounted(work: int) -> None:
    """config_roots tells its caller how much it reads; these texts are short."""


def test_a_package_has_its_own_config() -> None:
    """podium 11: the root script runs the tests of `server`, whose config names the setup file."""
    files = {
        "package.json": scripts("npm run test -w server"),
        "server/package.json": scripts("vitest run"),
        "server/vitest.config.ts": "export default { test: { setupFiles: ['src/testSetup.ts'] } };",
        "server/src/testSetup.ts": "import './more';",
        "server/src/more.ts": "",
        "server/src/app.ts": "",
        "src/testSetup.ts": "",
    }
    assert scan(files).paths == {"server/src/testSetup.ts", "server/src/more.ts"}


@pytest.mark.parametrize(
    ("files", "found"),
    [
        (
            {"jest.config.js": "module.exports = { projects: ['<rootDir>/packages/a'] };",
             "packages/a/jest.config.js": JEST, "packages/a/s.ts": "", "packages/a/package.json": "{}", "s.js": ""},
            {"packages/a/s.ts"},
        ),
        (
            {"package.json": scripts("npm test --workspaces"),
             "packages/a/package.json": json.dumps({"jest": {"setupFiles": ["<rootDir>/test/s.js"]}}),
             "packages/a/test/s.js": "", "test/s.js": ""},
            {"packages/a/test/s.js"},
        ),
        (
            {"package.json": scripts("cd packages/a && jest -c conf/ci.js"), "packages/a/conf/ci.js": JEST,
             "packages/a/conf/s.js": "", "packages/a/s.js": ""},
            {"packages/a/conf/ci.js", "packages/a/conf/s.js", "packages/a/s.js"},
        ),
        (
            {"packages/a/package.json": "{}", "packages/a/conf/vitest.config.ts": JEST, "packages/a/s.js": ""},
            {"packages/a/s.js"},
        ),
        (
            {"vitest.workspace.ts": "export default ['./conf/unit.ts', 'packages/*'];", "conf/unit.ts": JEST,
             "conf/s.js": "", "packages/a/vitest.config.e2e.ts": JEST, "packages/a/s.js": ""},
            {"conf/unit.ts", "conf/s.js", "packages/a/s.js"},
        ),
    ],
)  # fmt: skip
def test_configs_in_other_folders(files: dict[str, str], found: set[str]) -> None:
    assert scan({**files, "src/a.js": ""}).paths == found


@pytest.mark.parametrize(
    ("config", "base"),
    [
        ("module.exports = { ...require('./jest.base'), verbose: true };", "jest.base.js"),
        ("const base = require('./jest.config.base.js');\nmodule.exports = base;", "jest.config.base.js"),
        ("module.exports = { preset: './conf/shared.js' };", "conf/shared.js"),
    ],
)
def test_a_shared_base_config_is_read_with_the_folders_of_the_config(config: str, base: str) -> None:
    files = {"jest.config.js": config, base: "module.exports = { setupFiles: ['<rootDir>/test/env.js', 'test/b.js'] };",
             "test/env.js": "", "test/b.js": "", "src/a.js": ""}  # fmt: skip
    assert scan(files).paths == {base, "test/env.js", "test/b.js"}


def test_a_base_of_a_base_and_a_base_two_packages_share() -> None:
    files = {
        "a/jest.config.js": "module.exports = require('../base');",
        "b/jest.config.js": "module.exports = require('../base');",
        "base.js": "module.exports = { ...require('./core'), globalSetup: '<rootDir>/g.js' };",
        "core.js": "module.exports = { setupFiles: ['<rootDir>/test/env.js'] };",
        **dict.fromkeys(("a/test/env.js", "b/test/env.js", "a/g.js", "b/g.js", "src/a.js"), ""),
    }
    assert scan(files).paths == set(files) - {"a/jest.config.js", "b/jest.config.js", "src/a.js"}


def test_a_package_config_that_projects_names_still_passes_its_base_on() -> None:
    files = {
        "vitest.config.ts": "export default { test: { projects: ['./packages/a/vitest.config.ts'] } };",
        "packages/a/vitest.config.ts": "import base from '../../shared';\nexport default base;",
        "shared.ts": "export default { test: { setupFiles: ['./s.ts'] } };",
        "packages/a/s.ts": "",
    }
    assert scan(files).paths == {"packages/a/vitest.config.ts", "shared.ts", "packages/a/s.ts"}


def test_a_plugin_a_config_imports_does_not_make_the_library_a_config() -> None:
    files = {
        "vite.config.ts": "import p from './plugin';\nexport default { plugins: [p()] };",
        "plugin.ts": "import { run } from './src/run';",
        "src/run.ts": "const name = 'src/eval';",
        "src/eval.ts": "",
    }
    assert scan(files).paths == {"plugin.ts", "src/run.ts"}


@pytest.mark.parametrize(
    ("script", "named"),
    [
        ("mocha -r ./test/s.js 'test/**/*.spec.js'", ["./test/s.js"]),
        ("mocha --require=test/s.js,ts-node/register", ["test/s.js", "ts-node/register"]),
        ("mocha --file 'test/s.js' && echo done", ["test/s.js"]),
        ("jest --setupFiles ./a.js ./b.js --ci x.js", ["./a.js", "./b.js"]),
        ("jest --setupFilesAfterEnv=./a.js", ["./a.js"]),
        ("jest --setup-files-after-env './a.js'; x.js", ["./a.js"]),
        ("node --import ./s.mjs --test", ["./s.mjs"]),
        ("cross-env NODE_OPTIONS=\"--require ./s.js\" jest", ["./s.js"]),
        ("NODE_OPTIONS=--import=./s.mjs vitest", ["./s.mjs"]),
        ("bash -c \"cd a && mocha -r './s.js'\"", ["./s.js"]),
        ("jest --ci --coverage test/a.test.js", []),
    ],
)  # fmt: skip
def test_the_files_a_command_line_loads(script: str, named: list[str]) -> None:
    assert config_scripts.loads(script) == named


def test_a_setup_file_named_only_by_a_script_or_mocha_opts() -> None:
    lines = ("mocha -r test/s", "cd packages/a && node --import ./i.mjs --test", "mocha --opts o.opts")
    setups = ("test/s.ts", "packages/a/i.mjs", "test/o.js", "p.js", "packages/b/test/f.js")
    files = {
        "package.json": scripts(*lines),
        "test/mocha.opts": "--require test/o.js\n--recursive\n",
        "o.opts": "-r ./p.js",
        "packages/b/package.json": "{}",
        "packages/b/test/mocha.opts": "--file test/f.js",
        **dict.fromkeys((*setups, "test/f.js"), ""),
    }
    assert scan(files).paths == {*setups, "o.opts"}


@pytest.mark.parametrize("load", ["require('..');", "require('../');", "import '..';"])
def test_the_root_folder_named_by_a_setup_file(load: str) -> None:
    files = {
        "package.json": json.dumps({"main": "lib/entry.js"}),
        "jest.config.js": "module.exports = { setupFiles: ['./test/s.js'] };",
        "test/s.js": load,
        **dict.fromkeys(("index.js", "index.ts", "lib/entry.ts", "test/index.js", "src/a.js"), ""),
    }
    assert scan(files).paths == {"test/s.js", "index.js", "index.ts", "lib/entry.ts"}


def test_the_entry_file_of_a_folder_and_a_stray_dot() -> None:
    files = {
        "package.json": json.dumps({"main": "main.js"}),
        "jest.config.js": "module.exports = { setupFiles: ['./s.js'] };",
        "s.js": "require('./packages/a');\nconst ext = name.split('.');",
        "packages/a/package.json": json.dumps({"main": "./lib/x"}),
        **dict.fromkeys(("packages/a/lib/x.js", "main.js", "index.js"), ""),
    }
    assert scan(files).paths == {"s.js", "packages/a/lib/x.js"}


def test_a_config_named_by_a_script_is_read_as_a_source_file_too() -> None:
    """Its bare `./h` may be a folder there: the config reading alone takes a lone alias value for no index file."""
    config = "module.exports = { moduleNameMapper: { x: './h' } };"
    files = {"package.json": scripts("jest -c conf/ci.js"), "conf/ci.js": config, "conf/h/index.js": ""}
    assert scan(files).paths == {"conf/ci.js", "conf/h/index.js"}


def test_eight_projects_on_one_line_do_not_reach_a_limit() -> None:
    projects = ", ".join(
        f"{{ root: 'p{i}', test: {{ name: 'n{i}', environment: 'node', setupFiles: ['./s.js'] }} }}" for i in range(8)
    )
    config = f"export default {{ test: {{ projects: [{projects}] }} }};"
    files = {"vitest.config.ts": config, **{f"p{i}/s.js": "" for i in range(8)}, "src/a.ts": "", "n1/s.js": ""}
    assert config_refs.config_roots(config, uncounted) == [f"p{i}" for i in range(8)]
    assert scan(files) == config_refs.Protection(frozenset(f"p{i}/s.js" for i in range(8)))


@pytest.mark.parametrize(
    ("value", "roots"),
    [
        ("'app', dir: 'x'", {"app"}),
        ("path.join(__dirname, 'packages', 'a'), name: 'x'", {"packages/a", "packages", "a", ", "}),
        (
            "path.resolve(path.dirname(fileURLToPath(new URL('.', import.meta.url))), 'app') }",
            {"app", ".", ", import.meta.url))), "},
        ),
        ("ci ? 'a' : 'b'\nname: 'x'", {"a", "b", " : "}),
        ("path.join(\n  __dirname,\n  'app',\n), name: 'x'", {"app"}),
        ("`${__dirname}/app`, name: `x`", {"app", "/app"}),
        ("path.join('app' /* not closed", {"app"}),
    ],
)
def test_the_value_of_a_root_option(value: str, roots: set[str]) -> None:
    found = set(config_refs.config_roots(f"module.exports = {{ rootDir: {value}", uncounted))
    assert "x" not in found
    assert found == roots


def test_a_hundred_packages_leave_other_code_writable() -> None:
    files = {
        "package.json": scripts(*(f"vitest run --root packages/p{i}" for i in range(100))),
        "vitest.config.ts": "import shared from './vitest.shared';\nexport default { ...shared, root: 'app' };",
        "vitest.shared.ts": "export default { test: { setupFiles: ['./test/s.ts'] } };",
        "src/a.ts": "",
    }
    for i in range(100):
        files |= {
            f"packages/p{i}/package.json": scripts("vitest run"),
            f"packages/p{i}/vitest.config.ts": "import s from '../../vitest.shared';\nexport default s;",
            f"packages/p{i}/test/s.ts": "",
            f"packages/p{i}/src/a.ts": "",
        }
    found = scan(files)
    assert found.complete
    assert found.paths == {"vitest.shared.ts", *(f"packages/p{i}/test/s.ts" for i in range(100))}


@pytest.mark.parametrize(
    ("limit", "module", "value", "message"),
    [
        ("MAX_FILES", config_refs, 2, "name more files than ddra follows"),
        ("MAX_TOTAL_BYTES", config_lookup, 200, "load more text than ddra reads"),
        ("MAX_LOOKUPS", config_lookup, 60, "name more paths and folders than ddra looks up"),
    ],
)
def test_each_limit_fails_closed_with_its_own_message(
    monkeypatch: pytest.MonkeyPatch, limit: str, module: object, value: int, message: str
) -> None:
    files = {"package.json": "{}", "jest.config.js": JEST, "s.js": "require('./a');\n" * 9, "a.js": "require('./b')",
             "b.js": "", "src/x.ts": "", "README.md": ""}  # fmt: skip
    read = {k: v.encode() for k, v in files.items()}.get
    assert dispatch.write_refusal_for(None, read, files)("src/x.ts") is None
    monkeypatch.setattr(module, limit, value)
    refusal = dispatch.write_refusal_for(None, read, files)
    assert message in (refusal("src/x.ts") or "")
    assert message not in (refusal("README.md") or "")


def test_many_large_files_stop_the_search_in_bounded_time() -> None:
    """2,000 files of 20 KB took 5 to 25 seconds, for each tree that was built."""
    body = "'./a'," * 3300
    files = {f"m{i}.js": f"require('./m{i + 1}.js');\n{body}" for i in range(1999)}
    files["jest.config.js"] = "module.exports = { setupFiles: ['./m0.js'] };"
    assert scan(files).stopped == "bytes"


def test_two_trees_with_the_same_files_share_one_search(monkeypatch: pytest.MonkeyPatch) -> None:
    """A run builds the same tree in several steps; a tree nothing is written to is not searched at all."""
    calls: list[int] = []
    real = config_refs.scan

    def counted(read: config_lookup.Reader, files: Collection[str]) -> config_refs.Protection:
        calls.append(1)
        return real(read, files)

    def tree(setup: str) -> CanonicalTree:
        texts = {"package.json": "{}", "jest.config.js": JEST, "s.js": setup, "h.js": "shared search"}
        return CanonicalTree({p: BaseFile(t.encode(), sha256(t.encode()), False) for p, t in texts.items()}, {})

    monkeypatch.setattr(config_refs, "scan", counted)
    a, b, c = tree("// 1"), tree("// 1"), tree("require('./h');")
    assert calls == []
    assert a.write_refusal("h.js") is None
    assert b.write_refusal("h.js") is None
    assert len(calls) == 1
    assert c.write_refusal("h.js") is not None
    assert len(calls) == 2
