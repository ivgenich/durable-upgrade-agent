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
