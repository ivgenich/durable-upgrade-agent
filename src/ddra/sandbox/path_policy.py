"""What the agent may read and write: path normalisation, escape and symlink rejection, an allowlist for writes.

Writes are an allowlist: only JS/TS source and test files (WRITABLE_SUFFIXES), outside protected and hidden
directories, and not a tool config file (jest/vitest/webpack/eslint configs, `.*rc.js`, `.pnpmfile.cjs`).
Everything else (JSON, YAML, shell scripts, Makefile, CODEOWNERS, renovate.json, tsconfig, ...) is refused with a
reason the agent sees. A denylist cannot keep up with every file a tool reads as configuration.

Paths are compared case-insensitively because the host filesystem (macOS) may be case-insensitive:
`.GIT/config` must be as protected as `.git/config`.
"""

import itertools
import re
from pathlib import Path, PurePosixPath

from ddra.approval import hidden_chars

CONTAINER_REPO = "/sandbox/repo"
MAX_PATH_LEN = 1024

# Any path with one of these as a directory component is off-limits for writes.
PROTECTED_DIRS = frozenset(
    {
        ".git",
        ".github",
        ".gitlab",
        ".circleci",
        ".buildkite",
        ".husky",
        ".githooks",
        "node_modules",
        ".yarn",
        ".devcontainer",
        ".vscode",
        ".idea",
        ".config",
    }
)
# The only file types the agent may write: JavaScript/TypeScript source and tests.
WRITABLE_SUFFIXES = frozenset({".js", ".cjs", ".mjs", ".ts", ".cts", ".mts", ".jsx", ".tsx"})
# JS files that tools load as configuration (test runners, bundlers, linters, package-manager hooks).
CONFIG_JS_NAMES = frozenset(
    {".pnpmfile.cjs", "pnpmfile.js", "gruntfile.js", "gulpfile.js", "jakefile.js", "dangerfile.js", "dangerfile.ts"}
)
_CONFIG_JS = re.compile(
    r"\.(?:config|conf)\."  # jest.config.js, vitest.config.mts, webpack.prod.config.js, karma.conf.js
    r"|^\.[a-z0-9_-]*rc(?:\.[a-z0-9]+)*$"  # .eslintrc.js, .mocharc.cjs, .babelrc.js, .prettierrc.mjs
)
# A file named after a tool (eslint.js, jest.ts) is its config only where configs live: not inside a source or test
# folder, where it is ordinary code (e.g. src/plugin-usage/eslint.ts in a real DepBench fix).
_TOOL_NAMED = re.compile(
    r"^(?:jest|vitest|vite|webpack|rollup|babel|eslint|prettier|mocha|ava|nyc|c8|karma|playwright|cypress|"
    r"tsup|esbuild|postcss|tailwind|stylelint|commitlint|lint-staged|wdio|nightwatch|jasmine|turbo)\.[^/]*$"
)
_CODE_DIRS = frozenset({"src", "lib", "test", "tests", "__tests__", "spec"})
# Files a test runner loads before or around every test (setup, teardown, presets): editing one changes what every
# test means. jest.setup.js, setupTests.ts, test/setup.js, global-setup.mjs, vitest.setup.ts, jest-preset.js.
_HARNESS = re.compile(
    r"^(?:setup|teardown|global[-_.]?(?:setup|teardown)|setup[-_.]?(?:tests?|files?|env))\.[^/]+$"
    r"|^(?:jest|vitest|mocha|ava|karma|jasmine|test|tests|spec|e2e)[._-](?:setup|teardown|preset)\.[^/]+$",
    re.IGNORECASE,
)
_TOOL_DIRS = frozenset({"jest", "vitest", "mocha", "karma", "ava", "playwright", "webpack", "babel", "eslint"})
# Harness by place rather than by name: module mocks a runner swaps in for real modules (`__mocks__/`), Cypress's
# per-spec support files (`cypress/support/`), the scripts package.json runs (`scripts/test.js` behind
# "test": "node scripts/test.js"), and setup or bootstrap code inside a test folder (`test/setup/index.js`,
# `test/_setup.js`, `test/bootstrap.js`). Plus any `*.setup.*` / `*.teardown.*` name.
_TEST_DIRS = frozenset({"test", "tests", "__tests__", "spec", "specs", "e2e", "cypress"})
_HARNESS_IN_TEST = re.compile(r"^_?(?:setup|bootstrap|teardown|support)(?:$|[._-])", re.IGNORECASE)
_A_TEST = re.compile(r"[._-](?:test|spec)\.[^/]+$", re.IGNORECASE)
_SETUP_NAME = re.compile(r"\.(?:setup|teardown)\.[^/]+$", re.IGNORECASE)
# Exact file names (any directory) the agent may never write: manifests, lockfiles, registry config, CI, hooks.
PROTECTED_FILES = frozenset(
    {
        "package.json",
        "package-lock.json",
        "npm-shrinkwrap.json",
        "yarn.lock",
        "pnpm-lock.yaml",
        ".npmrc",
        ".yarnrc",
        ".yarnrc.yml",
        ".gitmodules",
        ".gitattributes",
        ".gitlab-ci.yml",
        ".travis.yml",
        "azure-pipelines.yml",
        "appveyor.yml",
        ".appveyor.yml",
        "bitbucket-pipelines.yml",
        ".drone.yml",
        "jenkinsfile",
        "codecov.yml",
        ".pre-commit-config.yaml",
        "lefthook.yml",
        ".lefthook.yml",
        ".simple-git-hooks.json",
        ".huskyrc",
        ".lintstagedrc",
    }
)


class PolicyError(ValueError):
    """The agent asked for a path it may not use. The message is safe to show to the agent."""


def _has_hidden(path: str) -> bool:
    return any(ch in "\t\n" or hidden_chars.is_hidden(ch) for ch in path)


def normalize(path: str) -> str:
    """Return a clean repo-relative POSIX path, or raise PolicyError.

    Container paths copied from test output (`/sandbox/repo/x`) are mapped to `x`; any other absolute path,
    `..` component, backslash, or control or other hidden character (a newline in a name would forge a section of
    the proposal diff) is refused.
    """
    if not path or len(path) > MAX_PATH_LEN or "\\" in path or _has_hidden(path):
        raise PolicyError(f"invalid path: {path!r}")
    if path == CONTAINER_REPO or path.startswith(CONTAINER_REPO + "/"):
        path = path[len(CONTAINER_REPO) :].lstrip("/") or "."
    if path.startswith("/") or path.startswith("~"):
        raise PolicyError(f"absolute paths outside {CONTAINER_REPO} are not allowed: {path}")
    parts = [p for p in PurePosixPath(path).parts if p != "."]
    if ".." in parts:
        raise PolicyError(f"path escapes the repository: {path}")
    return "/".join(parts) or "."


def write_refusal(rel: str) -> str | None:
    """Why the agent may not write this normalised path, or None if it may. The reason is shown to the agent."""
    parts = [p.casefold() for p in PurePosixPath(rel).parts]
    if not parts or rel == ".":
        return "cannot write the repository root"
    name = parts[-1]
    if any(p in PROTECTED_DIRS for p in parts):
        return f"{rel} is protected (inside or named {', '.join(sorted(set(parts) & PROTECTED_DIRS))})"
    if name in PROTECTED_FILES:
        return f"{rel} is protected: manifests, lockfiles, registry config, CI and git files are off-limits"
    if hidden := [p for p in parts[:-1] if p.startswith(".")]:
        return f"{rel} is inside the hidden directory {hidden[0]}/ (tool configuration); only source files are writable"
    if name.startswith("."):
        return (
            f"{rel} is a hidden file (.pnp.cjs, .eleventy.js, ...: tool configuration); only source files are writable"
        )
    suffix = PurePosixPath(name).suffix
    if suffix not in WRITABLE_SUFFIXES:
        allowed = " ".join(sorted(WRITABLE_SUFFIXES))
        return f"{rel} is not a JS/TS source or test file; the agent may only edit files ending in {allowed}"
    tool_config = _TOOL_NAMED.search(name) and not _CODE_DIRS & set(parts[:-1])
    under_config = any(a == "config" and b in _TOOL_DIRS for a, b in itertools.pairwise(parts[:-1]))
    if name in CONFIG_JS_NAMES or _CONFIG_JS.search(name) or tool_config or under_config:
        return f"{rel} is tool configuration (test runner, bundler, linter or package manager); fix source instead"
    if _HARNESS.search(name) or _SETUP_NAME.search(name) or _harness_place(parts):
        return f"{rel} is test harness setup (loaded around every test); fix source or the tests themselves instead"
    return None


def _harness_place(parts: list[str]) -> bool:
    """`__mocks__/` or top-level `scripts/` anywhere on the path, or a setup/bootstrap/support file or folder
    below a test folder."""
    if parts[0] == "scripts" or any(p == "__mocks__" for p in parts[:-1]):
        return True
    below_test = list(itertools.dropwhile(lambda p: p not in _TEST_DIRS, parts))[1:]
    if below_test and _A_TEST.search(below_test[-1]):
        below_test.pop()  # test/support-matrix.test.js is a test, not support code
    return any(_HARNESS_IN_TEST.search(p) for p in below_test)


def check_writable(path: str) -> str:
    """Normalise `path` and refuse anything outside the write allowlist. Returns the repo-relative path."""
    rel = normalize(path)
    if (why := write_refusal(rel)) is not None:
        raise PolicyError(why)
    return rel


def is_node_modules(rel: str) -> bool:
    return rel.split("/", 1)[0].casefold() == "node_modules"


def resolve_under(root: Path, rel: str) -> Path:
    """Map a normalised path to a real file under `root`, refusing symlinks anywhere along the way."""
    current = root
    for part in PurePosixPath(rel).parts:
        if part == ".":
            continue
        current = current / part
        if current.is_symlink():
            raise PolicyError(f"symlinks are not followed: {rel}")
    resolved = current.resolve()
    if not resolved.is_relative_to(root.resolve()):
        raise PolicyError(f"path escapes the repository: {rel}")
    return resolved
