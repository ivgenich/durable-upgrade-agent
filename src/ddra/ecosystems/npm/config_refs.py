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
left unread could be a setup file).

A value is looked up from the config's folder, the repo root (mocha's working directory) and each literal `rootDir`
or `root`. Every file it could mean is protected: with any JS or TS suffix, the TypeScript source of a .js name, and
the index file of a folder. A lone word, `.`, and the value of an alias name no index file: jest
`moduleNameMapper: {"^@/(.*)": "<rootDir>/src"}` is a folder to search, and following src/index.ts would take in the
whole library. Options that name folders or patterns (DIR_OPTIONS) are not read at all. Globs and package names name
no file and are left alone. Refusing a file that only looks like a reference costs the agent a write, never a check.
What is still missed: docs/THREAT_MODEL.md, "Config files".
"""

import json
import posixpath
import re
from collections import deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from ddra.ecosystems.npm.config_readings import MAX_PATH, joined, segments, without_aliases, words
from ddra.ecosystems.npm.config_strings import OptionDropper, strings

Reader = Callable[[str], bytes | None]

_RUNNER_CONFIGS = ("jest.config", "vitest.config", "vite.config", "vitest.workspace", "vitest.projects")
_MOCHARC = (".mocharc.js", ".mocharc.cjs", ".mocharc.mjs", ".mocharc.json", ".mocharc.jsonc", ".mocharc.yml",
            ".mocharc.yaml")  # fmt: skip
CONFIG_FILES = (
    *(f"{stem}.{ext}" for stem in _RUNNER_CONFIGS for ext in ("js", "cjs", "mjs", "ts", "cts", "mts", "json")),
    *_MOCHARC,
)
PACKAGE = "package.json"
PACKAGE_FIELDS = ("jest", "mocha", "c8", "nyc")
SUFFIXES = ("", ".js", ".cjs", ".mjs", ".ts", ".cts", ".mts", ".jsx", ".tsx", ".json")
INDEX = tuple(f"/index{s}" for s in SUFFIXES if s)
CODE_SUFFIXES = tuple(s for s in SUFFIXES if s and s != ".json")
COMPILED = (".js", ".jsx", ".mjs", ".cjs")  # TypeScript code imports ./h.js and means ./h.ts
MAX_FILES = 2000
MAX_ROOTS = 20  # folders named by rootDir or root; with more, the search is incomplete (fails closed)
# Options whose values are folders or patterns, never a file that runs (jest, vitest, mocha).
DIR_OPTIONS = ("roots", "rootDir", "testPathIgnorePatterns", "moduleDirectories", "modulePaths",
               "modulePathIgnorePatterns", "coveragePathIgnorePatterns", "watchPathIgnorePatterns",
               "transformIgnorePatterns", "testMatch", "testRegex", "collectCoverageFrom", "coverageDirectory",
               "cacheDirectory", "dir", "root", "include", "exclude", "ignore", "watchExclude", "outputFile",
               "reportsDirectory")  # fmt: skip
MAX_BYTES = 1_000_000
_GLOB = set("*?{}[]!")
# A config path on a script's command line: `--config x`, `--config=x`, `-c x`, `-c=x` (mocha's `-c` takes no value:
# the next word is then only a file that looks like a reference, which costs the agent a write, never a check).
_CONFIG_FLAG = re.compile(r"""(?:^|[\s;&|(])(?:--config|-c)(?:=|\s+)(?:"([^"]+)"|'([^']+)'|([^\s"';&|()]+))""")
_IMPORT = re.compile(r"""(?:\brequire\s*\(|\bimport\s*\(|\bfrom|\bimport)\s*(?:"([^"\n]+)"|'([^'\n]+)'|`([^`$\n]+)`)""")
_drop_dir_options = OptionDropper(DIR_OPTIONS)
_ROOT_OPTION = re.compile(r"""\b(?:rootDir|root)\b["']?\s*:\s*([^\n]{0,300})""")
_ROOT_FLAG = re.compile(r"""\s--(?:rootDir|root)(?:=|\s+)["']?([^\s"';&|()]+)""")


@dataclass(frozen=True, slots=True)
class Protection:
    """The protected paths, and whether the search finished (False: it stopped at MAX_FILES or MAX_ROOTS)."""

    paths: frozenset[str]
    complete: bool


@dataclass(frozen=True, slots=True)
class Ref:
    """One value that may name a file. `index`: it may also name a folder's index file. `nearest`: an import, which
    is looked up next to its file; the repo root counts only when nothing is there."""

    value: str
    index: bool = False
    nearest: bool = False


def protected(read: Reader) -> frozenset[str]:
    """The base-tree paths a runner config points at, the configs' own imports, and what those import."""
    return scan(read).paths


def scan(read: Reader) -> Protection:
    """protected(), and whether the search got through every reference before MAX_FILES."""
    package = _text(read, PACKAGE)
    scripts = _scripts(package) if package is not None else []
    named = script_configs(read, scripts)
    found = set(named)  # a config named on the command line: the file itself, like jest.config.js by path_policy
    todo: deque[str] = deque()
    complete = True
    for name in dict.fromkeys((*CONFIG_FILES, *named)):
        text = _text(read, name)
        if text is not None:
            roots = config_roots(name, text, scripts)
            complete = complete and len(roots) <= MAX_ROOTS
            todo.extend(targets(read, name, config_values(name, text), roots[:MAX_ROOTS]))
    if package is not None:
        values, roots = package_values(package, scripts)
        complete = complete and len(roots) <= MAX_ROOTS
        todo.extend(targets(read, PACKAGE, values, roots[:MAX_ROOTS]))
    while todo:
        path = todo.popleft()
        if path in found:
            continue
        if len(found) >= MAX_FILES:
            return Protection(frozenset(found), complete=False)
        found.add(path)
        text = _text(read, path)
        if text is not None and _is_code(path):
            todo.extend(targets(read, path, code_values(text)))
    return Protection(frozenset(found), complete)


def is_code(path: str) -> bool:
    """A JS or TS file (what a runner can load)."""
    return _is_code(path)


def _text(read: Reader, path: str) -> str | None:
    data = read(path)
    if data is None or len(data) > MAX_BYTES:
        return None
    return data.decode("utf-8", "replace")


def _is_code(path: str) -> bool:
    return path.endswith(CODE_SUFFIXES)


def _pathlike(value: str) -> bool:
    """A value that may name a folder with an index file: not a lone word (`node`, `src`) and not `.` or `..`."""
    return "/" in value and posixpath.normpath(value.replace("<rootDir>/", "")) not in (".", "..")


def config_values(name: str, text: str) -> list[Ref]:
    """Every value of a config that may name a file. strings() of the text with the folder options left out is the
    base; the other readings only add to it (config_readings)."""

    def read_all(part: str) -> list[str]:
        found = [*strings(part), *segments(part), *joined(part)]
        return [*found, *words(part)] if name.endswith((".yml", ".yaml")) else found

    body = _drop_dir_options(text)
    files = {v for v in read_all(without_aliases(body)) if _pathlike(v)}
    refs = [Ref(v, index=True, nearest=True) for v in _imports(text)]
    return list(dict.fromkeys([*refs, *(Ref(v, index=v in files) for v in read_all(body))]))


def code_values(text: str) -> list[Ref]:
    """Every relative string of a followed source file, and the paths it builds from literal parts."""
    imports = set(_imports(text))
    relative = [v for v in (*strings(text), *segments(text)) if v.startswith(".")]
    refs = [Ref(v, index=True, nearest=v in imports) for v in relative]
    return list(dict.fromkeys([*refs, *(Ref(v, index=True) for v in joined(text))]))


def package_values(text: str, scripts: list[str]) -> tuple[list[Ref], list[str]]:
    """The values of package.json's runner fields, and the folders they are looked up in."""
    fields = [value for field in PACKAGE_FIELDS if (value := _package(text).get(field)) is not None]
    refs = [Ref(v, index=index and _pathlike(v)) for value in fields for v, index in _walk(value)]
    roots = [v["rootDir"] for v in fields if isinstance(v, dict) and isinstance(v.get("rootDir"), str)]
    return list(dict.fromkeys(refs)), _root_folders("", [*roots, *_script_roots(scripts)])


def config_roots(name: str, text: str, scripts: list[str]) -> list[str]:
    """The folders a config's values are looked up in: its own, the repo root, and each literal `rootDir` or `root`
    of the config or of a script's command line, from either."""
    named = [v for m in _ROOT_OPTION.finditer(text) for v in (*segments(m.group(1)), *joined(m.group(1)))]
    return _root_folders(posixpath.dirname(name), [*named, *_script_roots(scripts)])


def _root_folders(here: str, named: Iterable[str]) -> list[str]:
    folders = [v for v in dict.fromkeys(named) if 0 < len(v) <= MAX_PATH]
    tried = [posixpath.normpath(posixpath.join(base, v.lstrip("/"))) for v in folders for base in (here, "")]
    return list(dict.fromkeys((here, "", *("" if p == "." else p for p in tried if not p.startswith("..")))))


def _script_roots(scripts: list[str]) -> list[str]:
    return [m.group(1) for script in scripts for m in _ROOT_FLAG.finditer(script)]


def _imports(text: str) -> list[str]:
    """The module names a config imports (`require`, `import(...)`, `import ... from`)."""
    return [next(g for g in m.groups() if g is not None) for m in _IMPORT.finditer(text)]


def _package(text: str) -> dict[str, object]:
    try:
        data = json.loads(text)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _scripts(text: str) -> list[str]:
    scripts = _package(text).get("scripts")
    return [v for v in scripts.values() if isinstance(v, str)] if isinstance(scripts, dict) else []


def script_configs(read: Reader, scripts: list[str]) -> list[str]:
    """The config files package.json scripts pass on the command line."""
    named = [next(g for g in m.groups() if g is not None) for v in scripts for m in _CONFIG_FLAG.finditer(v)]
    return targets(read, PACKAGE, [Ref(v) for v in named], _root_folders("", _script_roots(scripts))[:MAX_ROOTS])


def _walk(value: object, index: bool = True) -> Iterable[tuple[str, bool]]:
    """Every string of a package.json field, and whether it may name a folder's index file (no alias may)."""
    if isinstance(value, str):
        yield value, index
    elif isinstance(value, dict):
        for key, item in value.items():
            if key in DIR_OPTIONS:
                continue
            yield key, False  # jest `transform` keys are patterns, values are paths: both are tried
            yield from _walk(item, index and key not in ("alias", "moduleNameMapper"))
    elif isinstance(value, list):
        for item in value:
            yield from _walk(item, index)


def targets(read: Reader, source: str, refs: Iterable[Ref], roots: Iterable[str] | None = None) -> list[str]:
    """Every base file `refs` may name from `source`. `roots`: the folders to look in, its own ahead."""
    folders = tuple(dict.fromkeys((posixpath.dirname(source), "") if roots is None else roots))
    out: dict[str, None] = {}
    for ref in refs:
        value = ref.value.replace("<rootDir>/", "").strip().lstrip("/")
        if not value or len(value) > MAX_PATH or _GLOB & set(value) or value.startswith("node:") or "://" in value:
            continue
        for folder in folders:
            hits = _existing(read, posixpath.normpath(posixpath.join(folder, value)), ref.index)
            out.update(dict.fromkeys(hits))
            if hits and ref.nearest:
                break
    return list(out)


def _existing(read: Reader, path: str, index: bool) -> list[str]:
    """Every base file `path` may resolve to. Which one a runner takes depends on its settings, so all count: with
    any suffix, the TypeScript source of a .js name, and with `index` a folder's index file."""
    if path.startswith("..") or path == "." or path.startswith("node_modules/") or "/node_modules/" in path:
        return []
    names = [path + s for s in SUFFIXES]
    if path.endswith(COMPILED):
        names += [path.rpartition(".")[0] + s for s in CODE_SUFFIXES]
    if index:
        names += [path + i for i in INDEX]
    return [name for name in dict.fromkeys(names) if read(name) is not None]
