"""security/pristine.py: which patch paths the deciding run leaves out (the head's bytes stay there)."""

import pytest

from ddra.security import pristine


@pytest.mark.parametrize(
    "path",
    [
        "tests/test_calc.py",
        "test/helpers.py",  # a helper in a test folder
        "pkg/testing/fixtures.py",
        "test_top.py",
        "calc_test.py",
        "conftest.py",
        "src/conftest.py",
        "pytest.ini",
        "pyproject.toml",
        "setup.cfg",
        "tox.ini",
        "sitecustomize.py",
        "src/evil.pth",
        ".github/workflows/ci.yml",
    ],
)
def test_python_test_and_harness_paths_are_left_out(path: str) -> None:
    assert pristine.is_test_path(path, "uv")
    assert pristine.is_test_path(path, "pip")


@pytest.mark.parametrize("path", ["src/calc.py", "calc/__init__.py", "pkg/contest.py", "src/attest.py"])
def test_python_source_is_kept(path: str) -> None:
    assert not pristine.is_test_path(path, "uv")


@pytest.mark.parametrize(
    "path",
    [
        "test/a.test.js",
        "src/a.spec.ts",
        "__tests__/a.js",
        "src/__mocks__/fs.js",
        "test.js",
        "jest.config.js",
        "vitest.config.mts",
        ".mocharc.cjs",
        "jest.setup.js",
        "setupTests.ts",
        "scripts/test.js",
        "package.json",
    ],
)
def test_npm_test_and_harness_paths_are_left_out(path: str) -> None:
    assert pristine.is_test_path(path, "npm")


@pytest.mark.parametrize("path", ["src/index.js", "lib/parse.ts", "src/speed.mjs"])
def test_npm_source_is_kept(path: str) -> None:
    assert not pristine.is_test_path(path, "npm")


def test_the_deciding_patch_keeps_only_source() -> None:
    patch = {"src/calc.py": "QQ==", "tests/test_calc.py": "QQ==", "conftest.py": "QQ=="}
    assert pristine.deciding_patch(patch, "uv") == {"src/calc.py": "QQ=="}
    assert pristine.dropped(patch, "uv") == ["conftest.py", "tests/test_calc.py"]
