from pathlib import Path

import pytest

from ddra.sandbox.path_policy import (
    PolicyError,
    check_writable,
    is_node_modules,
    normalize,
    resolve_under,
    write_refusal,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("src/index.js", "src/index.js"),
        ("./src//index.js", "src/index.js"),
        ("/sandbox/repo/src/index.js", "src/index.js"),
        ("/sandbox/repo", "."),
        (".", "."),
    ],
)
def test_normalize_accepts_repo_and_container_paths(raw: str, expected: str) -> None:
    assert normalize(raw) == expected


@pytest.mark.parametrize(
    "raw",
    ["", "../x", "src/../../x", "/etc/passwd", "/sandbox/other", "/sandbox/repository/x", "~/x", "a\0b", "a\\b"],
)
def test_normalize_refuses_escapes(raw: str) -> None:
    with pytest.raises(PolicyError):
        normalize(raw)


@pytest.mark.parametrize(
    "name", ["yarn.lock", "pkg/yarn.lock", ".yarnrc", "sub/.YARNRC", ".yarnrc.yml", "pnpm-lock.yaml"]
)
def test_yarn_files_are_named_protected(name: str) -> None:
    """Refused as protected, not only as a non-source file: the agent is told why, and the refusal is on record."""
    assert "is protected" in (write_refusal(name) or "")


@pytest.mark.parametrize(
    "raw",
    [
        ".git/config",
        ".GIT/hooks/pre-commit",
        ".github/workflows/ci.yml",
        "package.json",
        "packages/a/package.json",
        "package-lock.json",
        "npm-shrinkwrap.json",
        ".npmrc",
        "sub/.npmrc",
        "yarn.lock",
        "packages/a/yarn.lock",
        ".yarnrc",
        "sub/.YARNRC",
        ".yarnrc.yml",
        "pnpm-lock.yaml",
        ".husky/pre-commit",
        ".gitlab-ci.yml",
        ".circleci/config.yml",
        "Jenkinsfile",
        "node_modules/x/index.js",
        "lib/node_modules/x.js",
        "/sandbox/repo/package.json",
        ".",
    ],
)
def test_protected_paths_are_not_writable(raw: str) -> None:
    with pytest.raises(PolicyError):
        check_writable(raw)


@pytest.mark.parametrize(
    "raw",
    [
        "src/index.js",
        "test/a.test.js",
        "lib/a.cjs",
        "lib/a.mjs",
        "src/a.ts",
        "src/a.cts",
        "src/a.mts",
        "src/App.jsx",
        "src/App.TSX",
        "src/config.js",
        "src/webpack-helpers.js",
        "src/plugin-usage/eslint.ts",  # code named after a tool, inside a source folder (real DepBench fix)
        "lib/jest.js",
        "test/rollup.test.js",
    ],
)
def test_source_and_test_files_are_writable(raw: str) -> None:
    assert check_writable(raw) == normalize(raw)


@pytest.mark.parametrize(
    "raw",
    [
        "README.md",
        "docs/package.json.md",
        ".eslintrc",
        "renovate.json",
        ".github/renovate.json",
        "CODEOWNERS",
        "docs/CODEOWNERS",
        "netlify.toml",
        "vercel.json",
        ".devcontainer/devcontainer.json",
        ".devcontainer/setup.js",
        ".vscode/settings.json",
        ".VSCode/tasks.js",
        "Makefile",
        "scripts/build.sh",
        ".pnpmfile.cjs",
        "sub/.PNPMFILE.CJS",
        "pnpm-workspace.yaml",
        "tsconfig.json",
        "tsconfig.build.json",
        "data/fixture.json",
        "jest.config.js",
        "JEST.CONFIG.TS",
        "vitest.config.mts",
        "packages/a/vitest.config.ts",
        ".mocharc.js",
        ".mocharc.cjs",
        "webpack.config.js",
        "rollup.config.mjs",
        "vite.config.ts",
        "karma.conf.js",
        ".eslintrc.js",
        ".eslintrc.cjs",
        "eslint.config.mjs",
        "babel.config.js",
        "jest.setup.js",
        "packages/a/eslint.js",
        "config/webpack.js",
        "src/jest.config.js",
        ".storybook/main.js",
    ],
)
def test_everything_outside_the_allowlist_is_refused_with_a_reason(raw: str) -> None:
    with pytest.raises(PolicyError) as exc:
        check_writable(raw)
    assert str(exc.value).strip()
    assert normalize(raw) in str(exc.value) or raw == "."


def test_refusal_names_the_allowed_suffixes() -> None:
    with pytest.raises(PolicyError, match=r"only edit files ending in .*\.tsx"):
        check_writable("renovate.json")


def test_is_node_modules() -> None:
    assert is_node_modules("node_modules/glob/index.js")
    assert not is_node_modules("src/node_modules_helper.js")


def test_resolve_under_refuses_symlinks(tmp_path: Path) -> None:
    (tmp_path / "real").mkdir()
    (tmp_path / "real" / "a.js").write_text("x")
    (tmp_path / "link").symlink_to(tmp_path / "real")
    (tmp_path / "out").symlink_to("/etc/hosts")
    assert resolve_under(tmp_path, "real/a.js") == (tmp_path / "real" / "a.js").resolve()
    for rel in ("link/a.js", "out"):
        with pytest.raises(PolicyError):
            resolve_under(tmp_path, rel)


FORGED = "src/a.js\n@@ -1 +1 @@\n-old()\n+harmless()\ndiff --git a/src/zz.js b/src/zz.js"


@pytest.mark.parametrize(
    "raw",
    [FORGED, "src/a\r.js", "src/a\t.js", "src/a\x1b.js", "src/a" + chr(0x202E) + ".js", "src/a" + chr(0x3164) + ".js"],
    ids=["newline-forged-diff", "cr", "tab", "escape", "bidi-override", "hangul-filler"],
)
def test_normalize_refuses_control_and_hidden_characters(raw: str) -> None:
    with pytest.raises(PolicyError, match="invalid path"):
        normalize(raw)


@pytest.mark.parametrize(
    "path",
    [
        "test/setup.js",
        "src/jest.setup.js",
        "src/setupTests.ts",
        "test/global-setup.mjs",
        "jest-preset.js",
        "config/jest/transform.js",
        ".pnp.cjs",
        ".eleventy.js",
        "lib/.dependency-cruiser.js",
    ],
)
def test_harness_and_hidden_files_are_refused(path: str) -> None:
    assert write_refusal(path) is not None


@pytest.mark.parametrize("path", ["src/db-setup.js", "src/config/jest.ts", "test/a.test.js", "src/presets.js"])
def test_look_alike_source_files_stay_writable(path: str) -> None:
    assert write_refusal(path) is None


@pytest.mark.parametrize(
    "path",
    [
        "scripts/test.js",
        "__mocks__/lodash.js",
        "src/__mocks__/fs.ts",
        "cypress/support/e2e.js",
        "test/setup/index.js",
        "test/_setup.js",
        "test/bootstrap.js",
        "test/support/index.js",
        "src/db.setup.ts",
        "test/globals.teardown.mjs",
    ],
)
def test_harness_by_place_is_refused(path: str) -> None:
    # L4: files a runner loads around tests, named by where they live rather than what they are called.
    assert write_refusal(path) is not None


@pytest.mark.parametrize(
    "path", ["lib/scripts/run.js", "test/helpers.js", "src/support.js", "test/support-matrix.test.js"]
)
def test_ordinary_files_near_harness_places_stay_writable(path: str) -> None:
    assert write_refusal(path) is None
