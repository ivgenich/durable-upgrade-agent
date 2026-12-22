"""ecosystems.npm.config_refs: the files base runner configs point at are protected from agent writes."""

import json

import pytest

from ddra.ecosystems import dispatch
from ddra.ecosystems.npm import config_refs


def reader(files: dict[str, str]) -> config_refs.Reader:
    return lambda path: files[path].encode() if path in files else None


def protected(files: dict[str, str]) -> set[str]:
    return set(config_refs.protected(reader(files)))


def test_jest_config_setup_files_and_their_imports() -> None:
    files = {
        "jest.config.js": (
            "const base = require('./config/base');\n"
            "module.exports = { ...base, globalSetup: '<rootDir>/test/global-setup.js',\n"
            "  setupFilesAfterEnv: ['./test/after-env'], testEnvironment: './test/env.js',\n"
            "  transform: { '^.+\\\\.js$': '<rootDir>/tools/transform.cjs' }, testMatch: ['**/*.test.js'] };\n"
        ),
        "config/base.js": "module.exports = { setupFiles: ['./x'] };",
        "test/global-setup.js": "const h = require('../lib/helper');\nmodule.exports = async () => h();",
        "test/after-env.ts": "import './more';",
        "test/more.ts": "",
        "test/env.js": "",
        "tools/transform.cjs": "",
        "lib/helper.js": "require('lodash');",
        "src/app.js": "",
        "test/app.test.js": "",
    }
    assert protected(files) == {
        "config/base.js",
        "test/global-setup.js",
        "test/after-env.ts",
        "test/more.ts",
        "test/env.js",
        "tools/transform.cjs",
        "lib/helper.js",
    }


def test_vitest_config_imports_and_setup() -> None:
    files = {
        "vitest.config.mts": (
            'import { defineConfig } from "vitest/config";\nimport plugin from "./build/plugin";\n'
            'export default defineConfig({ plugins: [plugin()], test: { setupFiles: ["test/setup.ts"],'
            ' globalSetup: "./test/global.ts" } });'
        ),
        "build/plugin.ts": "",
        "test/setup.ts": "",
        "test/global.ts": "",
        "src/a.ts": "",
    }
    assert protected(files) == {"build/plugin.ts", "test/setup.ts", "test/global.ts"}


def test_mocharc_yaml_and_package_json_fields() -> None:
    files = {
        ".mocharc.yml": "require:\n  - test/hooks.js\n  - ts-node/register\nspec: 'test/**/*.spec.js'\n",
        "package.json": json.dumps({"mocha": {"file": ["./test/root.js"]}, "scripts": {"test": "mocha lib/x.js"}}),
        "test/hooks.js": "",
        "test/root.js": "",
        "lib/x.js": "",
    }
    assert protected(files) == {"test/hooks.js", "test/root.js"}


def test_outside_paths_and_node_modules_are_ignored() -> None:
    files = {"jest.config.js": "module.exports = { setupFiles: ['../up.js', 'node_modules/x/y.js', '/abs.js'] };"}
    assert protected(files) == set()


def test_write_refusal_for_an_npm_tree() -> None:
    files = {"package.json": "{}", "jest.config.js": "module.exports = { globalSetup: './setup.js' };",
             "setup.js": "", "src/a.js": ""}  # fmt: skip
    refusal = dispatch.write_refusal_for(None, reader(files))
    assert refusal("setup.js") is not None
    assert "test-runner config" in (refusal("setup.js") or "")
    assert refusal("src/a.js") is None


def test_a_config_named_on_the_command_line_is_read_and_protected() -> None:
    """`jest --config <path>` used to give an empty set: the config's own references went unprotected."""
    for script in ("jest --config conf/jest.ci.js", "jest --config=conf/jest.ci.js", "vitest run -c conf/jest.ci.js",
                   "eslint . && jest -c 'conf/jest.ci.js' --ci"):  # fmt: skip
        files = {
            "package.json": json.dumps({"scripts": {"test": script}}),
            "conf/jest.ci.js": "module.exports = { setupFiles: ['<rootDir>/test/setup.js'] };",
            "test/setup.js": "require('./helper');",
            "test/helper.js": "",
            "test/a.test.js": "",
        }
        assert protected(files) == {"conf/jest.ci.js", "test/setup.js", "test/helper.js"}, script


def test_direct_references_come_before_the_cap() -> None:
    """Breadth first: a setupFiles entry is protected even when an earlier import chain is longer than the cap."""
    chain = {f"lib/m{i}.js": f"require('./m{i + 1}');" for i in range(config_refs.MAX_FILES + 5)}
    files = {
        "jest.config.js": "module.exports = { globalSetup: './lib/m0.js', setupFiles: ['./test/setup.js'] };",
        "test/setup.js": "",
        **chain,
    }
    found = config_refs.scan(reader(files))
    assert "test/setup.js" in found.paths
    assert found.complete is False


def test_a_search_cut_at_the_cap_fails_closed() -> None:
    chain = {f"lib/m{i}.js": f"require('./m{i + 1}');" for i in range(config_refs.MAX_FILES + 5)}
    files = {"package.json": "{}", "jest.config.js": "module.exports = { globalSetup: './lib/m0.js' };", **chain,
             "src/a.js": "", "README.md": ""}  # fmt: skip
    refusal = dispatch.write_refusal_for(None, reader(files))
    assert "more files than ddra follows" in (refusal("src/a.js") or "")
    assert refusal(f"lib/m{config_refs.MAX_FILES + 3}.js") is not None  # the files past the cap too
    assert refusal("README.md") is None or "more files" not in (refusal("README.md") or "")


def test_a_complete_search_leaves_other_code_writable() -> None:
    files = {"package.json": "{}", "jest.config.js": "module.exports = { globalSetup: './setup.js' };",
             "setup.js": "", "src/a.js": ""}  # fmt: skip
    assert config_refs.scan(reader(files)).complete is True
    assert dispatch.write_refusal_for(None, reader(files))("src/a.js") is None


def test_a_folder_option_does_not_take_in_the_library() -> None:
    """The reviewer's case: jest `roots: ["<rootDir>/src"]` named src/index.ts, which pulled in 600 modules and
    hit the cap, so no JS or TS file could change."""
    files = {"package.json": json.dumps({"scripts": {"test": "jest"}, "jest": {"roots": ["<rootDir>/src"]}})}
    files["src/index.ts"] = "\n".join(f'export * from "./m{i}";' for i in range(2600))
    files |= {f"src/m{i}.ts": f"export const v{i} = {i};\n" for i in range(2600)}
    found = config_refs.scan(reader(files))
    assert found.complete is True
    assert found.paths == frozenset()
    assert dispatch.write_refusal_for(None, reader(files))("src/m5.ts") is None


def test_folder_options_in_js_and_yaml_configs_are_not_read() -> None:
    files = {
        "jest.config.js": (
            "module.exports = {\n  roots: ['<rootDir>/src', '<rootDir>/lib'],\n  rootDir: '.',\n"
            "  modulePaths: ['<rootDir>/lib'],\n  setupFiles: ['./test/setup'],\n};\n"
        ),
        ".mocharc.yml": "spec:\n  - test/\nignore:\n  - src/skip.js\nrequire:\n  - test/hooks.js\n",
        "src/index.js": "",
        "lib.js": "",
        "src/skip.js": "",
        "test/setup.js": "",
        "test/hooks.js": "",
        "test/index.js": "",
    }
    # `spec: test/` may be a folder with an index file, as a setup file's value may: it is protected too.
    assert protected(files) == {"test/setup.js", "test/hooks.js", "test/index.js"}


def test_an_import_or_a_path_value_may_name_a_folder_index() -> None:
    files = {
        "vitest.config.mjs": "import shared from './config';\nexport default { test: { setupFiles: './setup' } };",
        "config/index.mjs": "",
        "setup/index.js": "",  # jest and vitest load it (tests/sandbox/test_config_refs_live.py)
    }
    assert protected(files) == {"config/index.mjs", "setup/index.js"}


def test_a_quoted_config_path_with_spaces() -> None:
    for script in ('jest --config "conf/my jest.js"', "jest -c 'conf/my jest.js'"):
        files = {
            "package.json": json.dumps({"scripts": {"test": script}}),
            "conf/my jest.js": "module.exports = { setupFiles: ['<rootDir>/test/setup.js'] };",
            "test/setup.js": "",
        }
        assert protected(files) == {"conf/my jest.js", "test/setup.js"}, script


JEST = "module.exports = { setupFiles: [%s] };"


@pytest.mark.parametrize(
    ("config", "files"),
    [
        (JEST % "'./test/s.js'", {"test/s.ts"}),
        (JEST % "'./test/s'", {"test/s.js", "test/s.ts", "test/s.tsx"}),
        (JEST % "'./test/s.js'", {"test/s.js", "test/s.ts"}),
        (JEST % "'./test/s.mjs'", {"test/s.mts"}),
        (JEST % "'./test/env'", {"test/env/index.ts"}),
        (JEST % "'./test/env'", {"test/env.js", "test/env/index.js"}),
        (JEST % "__dirname + '/test/env.js'", {"test/env.js"}),
        (JEST % "`${__dirname}/test/env.js`", {"test/env.js"}),
        (JEST % "path.join(__dirname, 'test', 'env.js')", {"test/env.js"}),
        (JEST % 'path.resolve(path.dirname(fileURLToPath(import.meta.url)), "test", "env")', {"test/env.ts"}),
        (JEST % "/* don't */ './test/env.js'", {"test/env.js"}),
        ("const a = `${b}/c`;\n" + JEST % "'./test/env.js'" + "\nconst d = `x`;", {"test/env.js"}),
        ("// it's\nmodule.exports = { rootDir: 'app', setupFiles: ['<rootDir>/test/env.js'] };", {"app/test/env.js"}),
        ("module.exports = { rootDir: path.join(__dirname, 'packages', 'a'), setupFiles: ['<rootDir>/s'] };",
         {"packages/a/s.ts"}),
    ],
)  # fmt: skip
def test_a_config_reference_missed_up_to_v0_4_0(config: str, files: set[str]) -> None:
    assert protected({"jest.config.js": config, "src/a.ts": "", **dict.fromkeys(files, "")}) == files


@pytest.mark.parametrize(
    ("setup", "files"),
    [
        ("import './h.js';", {"test/h.ts"}),
        ("import './h.js';", {"test/h.js", "test/h.tsx"}),
        ("import './h.jsx';", {"test/h.tsx"}),
        ("import './h';", {"test/h.ts", "test/h/index.ts"}),
        ("require(__dirname + '/h.js');", {"test/h.js"}),
        ("require(path.join(__dirname, 'h.js'));", {"test/h.js"}),
        ("require(path.resolve(__dirname, '..', 'lib', 'h'));", {"lib/h.js"}),
        ("// don't\nconst a = 1; /* it's */ require('./h');", {"test/h.js"}),
        ("const a = `${b}`;\nrequire('./h');\nconst c = `d`;", {"test/h.js"}),
    ],
)
def test_a_reference_of_a_setup_file_missed_up_to_v0_4_0(setup: str, files: set[str]) -> None:
    tree = {"jest.config.js": JEST % "'./test/s.ts'", "test/s.ts": setup, "src/a.ts": "", **dict.fromkeys(files, "")}
    assert protected(tree) == {"test/s.ts", *files}


def test_yaml_scalars_package_root_dir_and_the_root_flag() -> None:
    named = {"test/hooks.js", "test/a.js", "b.js"}
    yaml = "require: test/hooks.js\nfile: [./test/a.js, b.js]\n"
    assert protected({".mocharc.yml": yaml, **dict.fromkeys(named, "")}) == named
    package = {"jest": {"rootDir": "app", "setupFiles": ["<rootDir>/s.js"]}}
    assert protected({"package.json": json.dumps(package), "app/s.ts": ""}) == {"app/s.ts"}
    scripts = {"scripts": {"test": "vitest run --root app"}}
    config = "export default { test: { setupFiles: ['./s.js'] } };"
    assert protected({"package.json": json.dumps(scripts), "vitest.config.ts": config, "app/s.js": ""}) == {"app/s.js"}


def test_an_import_stays_next_to_its_file_when_it_is_there() -> None:
    files = {"jest.config.js": JEST % "'./test/s'", "test/s.js": "import './h';", "test/h.js": "", "h.js": ""}
    assert protected(files) == {"test/s.js", "test/h.js"}


def test_a_stray_dot_an_alias_and_a_lone_word_do_not_take_in_the_library() -> None:
    config = (
        "const ext = name.split('.');\nexport default {\n"
        " resolve: { alias: { '@': path.resolve(__dirname, './src'), '~': './src' } },\n"
        " test: { environment: 'node', name: 'src' } };"
    )
    files = {"vitest.config.ts": config, "index.ts": "", "src/index.ts": "", "node/index.ts": ""}
    assert protected(files) == set()


def test_more_roots_than_the_search_tries_fail_closed() -> None:
    roots = "\n".join(f"rootDir: 'p{i}'," for i in range(config_refs.MAX_ROOTS + 1))
    found = config_refs.scan(reader({"jest.config.js": roots, "src/a.js": ""}))
    assert found.complete is False
