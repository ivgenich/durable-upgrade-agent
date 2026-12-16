"""The repo files an npm test-runner config on the base tree points at: they run at config or test time (jest
globalSetup, globalTeardown, setupFiles, setupFilesAfterEnv, testEnvironment, transform; vitest setupFiles,
globalSetup and whatever the config imports; mocha require, file and spec setup in .mocharc or package.json), so
the agent must not change them. dispatch.write_refusal_for refuses writes to every path protected() returns.

Configs are JS, TS, JSON or YAML, and ddra never runs them. So every string in a config (and every relative
import) that names a file of the base tree is protected, and so is every file those files import with a relative
path, to MAX_FILES. A string resolves from the root (jest's <rootDir>, mocha's working directory) and from the
config's folder, as is and with a JS or TS suffix, or as a folder's index file. Globs and package names name no
file and are left alone. Refusing a file that only looks like a reference costs the agent a write, never a check.
"""

import json
import posixpath
import re
from collections.abc import Callable, Iterable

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
MAX_FILES = 500
MAX_BYTES = 1_000_000
_STRING = re.compile(
    r"""(?:"((?:[^"\\\n]|\\.)*)"|'((?:[^'\\\n]|\\.)*)'|`([^`$\\]*)`|^\s*-\s*([^\s#'"][^\s#]*))""", re.M
)
_GLOB = set("*?{}[]!")


def protected(read: Reader) -> frozenset[str]:
    """The base-tree paths a runner config points at, the configs' own imports, and what those import."""
    found: set[str] = set()
    todo: list[str] = []
    for name in CONFIG_FILES:
        text = _text(read, name)
        if text is not None:
            todo.extend(_targets(read, name, _strings(text)))
    package = _text(read, "package.json")
    if package is not None:
        todo.extend(_targets(read, "package.json", _package_strings(package)))
    while todo and len(found) < MAX_FILES:
        path = todo.pop()
        if path in found:
            continue
        found.add(path)
        text = _text(read, path)
        if text is not None and _is_code(path):
            todo.extend(_targets(read, path, [s for s in _strings(text) if s.startswith(".")]))
    return frozenset(found)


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
            yield key  # jest `transform` keys are patterns, values are paths: both are tried
            yield from _walk(item)
    elif isinstance(value, list):
        for item in value:
            yield from _walk(item)


def _targets(read: Reader, source: str, strings: Iterable[str]) -> list[str]:
    here = posixpath.dirname(source)
    out = []
    for raw in strings:
        value = raw.replace("<rootDir>/", "").strip()
        if not value or len(value) > 300 or _GLOB & set(value) or value.startswith(("/", "node:")) or "://" in value:
            continue
        for base in dict.fromkeys((here, "")):
            if (hit := _existing(read, posixpath.normpath(posixpath.join(base, value)))) is not None:
                out.append(hit)
                break
    return out


def _existing(read: Reader, path: str) -> str | None:
    if path.startswith("..") or path == "." or path.startswith("node_modules/") or "/node_modules/" in path:
        return None
    for candidate in (*(path + s for s in SUFFIXES), *(path + i for i in INDEX)):
        if read(candidate) is not None:
            return candidate
    return None
