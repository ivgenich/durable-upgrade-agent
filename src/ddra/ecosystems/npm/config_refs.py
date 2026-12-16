"""The repo files an npm test-runner config on the base tree points at: they run at config or test time (jest
globalSetup, globalTeardown, setupFiles, setupFilesAfterEnv, testEnvironment, transform; vitest setupFiles,
globalSetup and whatever the config imports; mocha require, file and spec setup in .mocharc or package.json), so
the agent must not change them. dispatch.write_refusal_for refuses writes to every path protected() returns.

Configs are JS, TS, JSON or YAML, and ddra never runs them. So every string in a config (and every relative
import) that names a file of the base tree is protected, and so is every file those files import with a relative
path. A config named on the command line of a package.json script (`jest --config x`, `vitest -c x`) counts as a
config too: it is protected and read like the default names. The search goes breadth first, so every file a
config names directly comes before files found through imports. It stops at MAX_FILES; then it is incomplete, and
dispatch refuses writes to every JS or TS file of the tree, with a reason the agent sees (fails closed: a file
left unread could be a setup file). A string resolves from the root (jest's <rootDir>, mocha's working directory)
and from the config's folder, as is or with a JS or TS suffix. Only an import (`require(...)`, `import ... from`,
and every relative string in a followed source file) may also name a folder's index file: a config value such as
jest `roots: ["<rootDir>/src"]` names a folder to search, not a module, and following src/index.ts would take in
the whole library. Options that name folders or patterns (DIR_OPTIONS) are not read at all. Globs and package
names name no file and are left alone. Refusing a file that only looks like a reference costs the agent a write,
never a check.
"""

import json
import posixpath
import re
from collections import deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass

Reader = Callable[[str], bytes | None]

_RUNNER_CONFIGS = ("jest.config", "vitest.config", "vite.config", "vitest.workspace", "vitest.projects")
_MOCHARC = (".mocharc.js", ".mocharc.cjs", ".mocharc.mjs", ".mocharc.json", ".mocharc.jsonc", ".mocharc.yml",
            ".mocharc.yaml")  # fmt: skip
CONFIG_FILES = (
    *(f"{stem}.{ext}" for stem in _RUNNER_CONFIGS for ext in ("js", "cjs", "mjs", "ts", "cts", "mts", "json")),
    *_MOCHARC,
)
PACKAGE_FIELDS = ("jest", "mocha", "c8", "nyc")
SUFFIXES = ("", ".js", ".cjs", ".mjs", ".ts", ".cts", ".mts", ".jsx", ".tsx", ".json")
INDEX = tuple(f"/index{s}" for s in SUFFIXES if s)
MAX_FILES = 2000
# Options whose values are folders or patterns, never a file that runs (jest, vitest, mocha).
DIR_OPTIONS = ("roots", "rootDir", "testPathIgnorePatterns", "moduleDirectories", "modulePaths",
               "modulePathIgnorePatterns", "coveragePathIgnorePatterns", "watchPathIgnorePatterns",
               "transformIgnorePatterns", "testMatch", "testRegex", "collectCoverageFrom", "coverageDirectory",
               "cacheDirectory", "dir", "root", "include", "exclude", "ignore", "watchExclude", "outputFile",
               "reportsDirectory")  # fmt: skip
MAX_BYTES = 1_000_000
_STRING = re.compile(
    r"""(?:"((?:[^"\\\n]|\\.)*)"|'((?:[^'\\\n]|\\.)*)'|`([^`$\\]*)`|^\s*-\s*([^\s#'"][^\s#]*))""", re.M
)
_GLOB = set("*?{}[]!")
# A config path on a script's command line: `--config x`, `--config=x`, `-c x`, `-c=x` (mocha's `-c` takes no value:
# the next word is then only a file that looks like a reference, which costs the agent a write, never a check).
_CONFIG_FLAG = re.compile(r"""(?:^|[\s;&|(])(?:--config|-c)(?:=|\s+)(?:"([^"]+)"|'([^']+)'|([^\s"';&|()]+))""")
_IMPORT = re.compile(r"""(?:\brequire\s*\(|\bimport\s*\(|\bfrom|\bimport)\s*(?:"([^"\n]+)"|'([^'\n]+)'|`([^`$\n]+)`)""")
# `key: value` for a DIR_OPTIONS key in a JS/TS/JSON/YAML config: an array, one string, or a YAML block list.
_DIR_OPTION = re.compile(
    r"""["']?\b(?:""" + "|".join(DIR_OPTIONS) + r""")\b["']?\s*:\s*"""
    r"""(?:\[[^\]]*\]|"[^"\n]*"|'[^'\n]*'|`[^`]*`|(?:\n[ \t]*-[^\n]*)+|[^\n,}]*)"""
)


@dataclass(frozen=True, slots=True)
class Protection:
    """The protected paths, and whether the search finished (False: it stopped at MAX_FILES)."""

    paths: frozenset[str]
    complete: bool


def protected(read: Reader) -> frozenset[str]:
    """The base-tree paths a runner config points at, the configs' own imports, and what those import."""
    return scan(read).paths


def scan(read: Reader) -> Protection:
    """protected(), and whether the search got through every reference before MAX_FILES."""
    found: set[str] = set()
    todo: deque[str] = deque()
    package = _text(read, "package.json")
    named = _targets(read, "package.json", _script_configs(package)) if package is not None else []
    found.update(named)  # a config named on the command line: the file itself, like jest.config.js by path_policy
    for name in dict.fromkeys((*CONFIG_FILES, *named)):
        text = _text(read, name)
        if text is not None:
            todo.extend(_targets(read, name, _imports(text), index=True))
            todo.extend(_targets(read, name, _strings(_DIR_OPTION.sub(" ", text))))
    if package is not None:
        todo.extend(_targets(read, "package.json", _package_strings(package)))
    while todo:
        path = todo.popleft()
        if path in found:
            continue
        if len(found) >= MAX_FILES:
            return Protection(frozenset(found), complete=False)
        found.add(path)
        text = _text(read, path)
        if text is not None and _is_code(path):
            todo.extend(_targets(read, path, [s for s in _strings(text) if s.startswith(".")], index=True))
    return Protection(frozenset(found), complete=True)


def is_code(path: str) -> bool:
    """A JS or TS file (what a runner can load)."""
    return _is_code(path)


def _text(read: Reader, path: str) -> str | None:
    data = read(path)
    if data is None or len(data) > MAX_BYTES:
        return None
    return data.decode("utf-8", "replace")


def _is_code(path: str) -> bool:
    return path.endswith(tuple(s for s in SUFFIXES if s and s != ".json"))


def _strings(text: str) -> list[str]:
    """Every quoted string (and YAML list item) in a config or source file."""
    return [next(g for g in m.groups() if g is not None) for m in _STRING.finditer(text)]


def _imports(text: str) -> list[str]:
    """The module names a config imports (`require`, `import(...)`, `import ... from`)."""
    return [next(g for g in m.groups() if g is not None) for m in _IMPORT.finditer(text)]


def _script_configs(text: str) -> list[str]:
    """The config paths package.json scripts pass on the command line."""
    try:
        data = json.loads(text)
    except ValueError:
        return []
    scripts = data.get("scripts") if isinstance(data, dict) else None
    if not isinstance(scripts, dict):
        return []
    return [
        next(g for g in m.groups() if g is not None)
        for v in scripts.values()
        if isinstance(v, str)
        for m in _CONFIG_FLAG.finditer(v)
    ]


def _package_strings(text: str) -> list[str]:
    try:
        data = json.loads(text)
    except ValueError:
        return []
    if not isinstance(data, dict):
        return []
    return [s for field in PACKAGE_FIELDS for s in _walk(data.get(field))]


def _walk(value: object) -> Iterable[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            if key in DIR_OPTIONS:
                continue
            yield key  # jest `transform` keys are patterns, values are paths: both are tried
            yield from _walk(item)
    elif isinstance(value, list):
        for item in value:
            yield from _walk(item)


def _targets(read: Reader, source: str, strings: Iterable[str], *, index: bool = False) -> list[str]:
    """The base files `strings` name from `source`; a folder's index file only when `index` (an import)."""
    here = posixpath.dirname(source)
    out = []
    for raw in strings:
        value = raw.replace("<rootDir>/", "").strip()
        if not value or len(value) > 300 or _GLOB & set(value) or value.startswith(("/", "node:")) or "://" in value:
            continue
        for base in dict.fromkeys((here, "")):
            if (hit := _existing(read, posixpath.normpath(posixpath.join(base, value)), index)) is not None:
                out.append(hit)
                break
    return out


def _existing(read: Reader, path: str, index: bool) -> str | None:
    if path.startswith("..") or path == "." or path.startswith("node_modules/") or "/node_modules/" in path:
        return None
    for candidate in (*(path + s for s in SUFFIXES), *(path + i for i in INDEX if index)):
        if read(candidate) is not None:
            return candidate
    return None
