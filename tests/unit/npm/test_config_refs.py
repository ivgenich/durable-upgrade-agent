"""ecosystems.npm.config_refs: the files base runner configs point at are protected from agent writes."""

import json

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
    assert protected(files) == {"test/setup.js", "test/hooks.js"}


def test_an_import_may_name_a_folder_index_a_value_may_not() -> None:
    files = {
        "vitest.config.mjs": "import shared from './config';\nexport default { test: { setupFiles: './setup' } };",
        "config/index.mjs": "",
        "setup/index.js": "",  # a folder named as a setup file: vitest would not load an index here either
    }
    assert protected(files) == {"config/index.mjs"}


def test_a_quoted_config_path_with_spaces() -> None:
    for script in ('jest --config "conf/my jest.js"', "jest -c 'conf/my jest.js'"):
        files = {
            "package.json": json.dumps({"scripts": {"test": script}}),
            "conf/my jest.js": "module.exports = { setupFiles: ['<rootDir>/test/setup.js'] };",
            "test/setup.js": "",
        }
        assert protected(files) == {"conf/my jest.js", "test/setup.js"}, script
