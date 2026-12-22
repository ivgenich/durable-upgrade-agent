"""The repo files an npm test-runner config on the base tree points at: they run at config or test time (jest
globalSetup, globalTeardown, setupFiles, setupFilesAfterEnv, testEnvironment, transform; vitest setupFiles,
globalSetup and whatever the config imports; mocha require, file and spec setup in .mocharc or package.json), so
the agent must not change them. dispatch.write_refusal_for refuses writes to every path protected() returns.

The search is best effort: configs are JS, TS, JSON or YAML, and ddra reads them as text and never runs them. So every
string in a config (and every relative import) that names a file of the base tree is protected, and so is every file
those files import with a relative path. Where the search starts:

    - every runner config by name (CONFIG_FILES, and names like vitest.e2e.config.ts) and every package.json with
      runner fields, in any folder: a package's tests may be run from the root (`npm test -w server`);
    - the configs and the files to load that a package.json script names, and test/mocha.opts (config_scripts).

A file a config imports is read as a config too (`...require('./jest.base')`), with the folders of the config that
imports it. So is every file named by a config that has `projects`, `extends` or `preset`.

A value is looked up from the config's folder, its package's folder and each literal `rootDir` or `root`
(config_lookup). A lone word, `.`, and the value of an alias name no index file: jest
`moduleNameMapper: {"^@/(.*)": "<rootDir>/src"}` is a folder to search, and following src/index.ts would take in the
whole library. Options that name folders or patterns (DIR_OPTIONS) are not read at all. Globs and package names name
no file and are left alone. Refusing a file that only looks like a reference costs the agent a write, never a check.

The search goes level by level, so every file a config names directly comes before files found through imports. It
stops at MAX_FILES files and at the limits of config_lookup: MAX_TOTAL_BYTES of text, MAX_LOOKUPS names, a file over
MAX_BYTES, a package.json nested deeper than MAX_DEPTH. Then it is incomplete, and dispatch refuses writes to every JS
or TS file of the tree, with a reason the agent sees (fails closed: a file left unread could be a setup file). What is
still missed: docs/THREAT_MODEL.md, "Config files".
"""

import posixpath
import re
from collections import deque
from collections.abc import Callable, Collection, Iterable, Iterator
from dataclasses import dataclass, field

from ddra.ecosystems.npm import config_scripts
from ddra.ecosystems.npm.config_lookup import CODE_SUFFIXES, PACKAGE, Lookup, Reader, Ref, Stopped, package_json
from ddra.ecosystems.npm.config_readings import MAX_PATH, joined, option_values, segments, without_aliases, words
from ddra.ecosystems.npm.config_strings import OptionDropper, strings

_RUNNER_CONFIGS = ("jest.config", "vitest.config", "vite.config", "vitest.workspace", "vitest.projects")
_MOCHARC = (".mocharc.js", ".mocharc.cjs", ".mocharc.mjs", ".mocharc.json", ".mocharc.jsonc", ".mocharc.yml",
            ".mocharc.yaml")  # fmt: skip
CONFIG_FILES = (
    *(f"{stem}.{ext}" for stem in _RUNNER_CONFIGS for ext in ("js", "cjs", "mjs", "ts", "cts", "mts", "json")),
    *_MOCHARC,
)
# vitest.config.e2e.ts, jest.unit.config.js: named by a script, by `projects`, or by a pattern in a workspace file.
# Not vite.config.test.ts, which is the test of a config.
_CONFIG_NAME = re.compile(
    r"^(?!.*\.(?:test|spec)\.[a-z]+$)(?:jest|vite|vitest)(?:\.[\w-]+){0,5}?\.(?:config|workspace|projects)(?:\.[\w-]+){0,5}?\.(?:[cm]?[jt]s|json)$"
)
MOCHA_OPTS = "test/mocha.opts"  # mocha up to 7: command-line flags in a file, read from the package's folder
PACKAGE_FIELDS = ("jest", "mocha", "c8", "nyc")
MAX_FILES = 2000
# Options whose values are folders or patterns, never a file that runs (jest, vitest, mocha).
DIR_OPTIONS = ("roots", "rootDir", "testPathIgnorePatterns", "moduleDirectories", "modulePaths",
               "modulePathIgnorePatterns", "coveragePathIgnorePatterns", "watchPathIgnorePatterns",
               "transformIgnorePatterns", "testMatch", "testRegex", "collectCoverageFrom", "coverageDirectory",
               "cacheDirectory", "dir", "root", "include", "exclude", "ignore", "watchExclude", "outputFile",
               "reportsDirectory")  # fmt: skip
_IMPORT = re.compile(r"""(?:\brequire\s*\(|\bimport\s*\(|\bfrom|\bimport)\s*(?:"([^"\n]+)"|'([^'\n]+)'|`([^`$\n]+)`)""")
_drop_dir_options = OptionDropper(DIR_OPTIONS)
_ROOT_OPTION = re.compile(r"""\b(?:rootDir|root)\b["']?\s*:\s*""")
_RUNNER = re.compile(r"\b(?:jest|vitest|mocha|c8|nyc)\b")
# An option that names a file to run: a file with one is a config, whatever its own name is.
_RUNS_FILES = re.compile(
    r"\b(?:setupFiles|setupFilesAfterEnv|globalSetup|globalTeardown|testEnvironment|snapshotSerializers)\b"
)
_NAMES_CONFIGS = re.compile(r"""\b(?:projects|extends|preset|workspace)\b["']?\s*:""")
_CONFIG_SUFFIXES = (*CODE_SUFFIXES, ".json", ".jsonc", ".yml", ".yaml")

# What a reference was read from (Edge.reading).
SCRIPT_CONFIG, SCRIPT_LOAD, FIELD, CONFIG, CODE = "script_config", "script_load", "package_field", "config", "code"


@dataclass(frozen=True, slots=True)
class Protection:
    """The protected paths. `stopped`: the limit the search stopped at ("files", "bytes", "lookups", "size" or
    "depth"), or None."""

    paths: frozenset[str]
    stopped: str | None = None

    @property
    def complete(self) -> bool:
        return self.stopped is None


@dataclass(frozen=True, slots=True)
class Edge:
    """One file the search reached: `source` names `target` with `ref`."""

    source: str
    target: str
    reading: str
    ref: Ref


@dataclass(frozen=True, slots=True)
class Where:
    """The folders a config's values may be relative to: `bases`, and each `named` root folder under each of them.
    `start`: the config is where the search starts, not a file that another config names."""

    bases: tuple[str, ...]
    named: tuple[str, ...] = ()
    start: bool = True

    def folders(self, here: str) -> list[str]:
        """`here` (the config's own folder), the bases, and the named folders from each."""
        bases = list(dict.fromkeys((here, *self.bases)))
        named = [v.lstrip("/") for v in dict.fromkeys(self.named) if 0 < len(v) <= MAX_PATH]
        tried = [posixpath.normpath(posixpath.join(base, v)) for v in named for base in bases]
        return list(dict.fromkeys((*bases, *("" if p == "." else p for p in tried if not p.startswith("..")))))


@dataclass(frozen=True, slots=True)
class _Config:
    """What one config's text says, read once."""

    refs: tuple[Ref, ...]
    roots: tuple[str, ...]
    names_configs: bool  # its values may be configs too (`projects`, `extends`, `preset`)
    is_base: bool  # so may the files it imports: it has a config's name or a runner option
    tried: set[str] = field(default_factory=set)  # the folders its values were already looked up in


def protected(read: Reader, files: Collection[str]) -> frozenset[str]:
    """The base-tree paths a runner config points at, the configs' own imports, and what those import."""
    return scan(read, files).paths


def scan(read: Reader, files: Collection[str], seen: Callable[[Edge], None] | None = None) -> Protection:
    """protected(), and whether the search got through every reference before a limit. `files`: every path of the base
    tree, to find the packages in it. `seen` is told every reference that names a file (bench/write_rule)."""
    search = _Search(read, files, seen)
    try:
        search.run()
    except Stopped as stop:
        return Protection(frozenset(search.found), stop.limit)
    return Protection(frozenset(search.found))


def config_names(files: Collection[str]) -> list[str]:
    """The runner configs of the tree by name, those in the root ahead."""
    return sorted((f for f in files if _is_config(f)), key=lambda f: (f.count("/"), f))


def _is_config(path: str) -> bool:
    name = posixpath.basename(path)
    return name in CONFIG_FILES or _CONFIG_NAME.search(name) is not None


def is_start(path: str) -> bool:
    """Where the search starts: a runner config by name, a package.json, or mocha's options file."""
    return _is_config(path) or posixpath.basename(path) == PACKAGE or path.endswith(".opts")


class _Search:
    def __init__(self, read: Reader, files: Collection[str], seen: Callable[[Edge], None] | None) -> None:
        self._seen = seen
        self._packages = sorted((f for f in files if posixpath.basename(f) == PACKAGE), key=lambda f: (f.count("/"), f))
        self._package_folders = {posixpath.dirname(f) for f in self._packages} | {""}
        self._names = config_names(files)
        self._lookup = Lookup(read)
        self._nested = False  # following the configs of other folders than the root
        self._configs: dict[str, _Config | None] = {}
        self._script_roots: dict[str, tuple[str, ...]] = {}  # package folder -> the root folders its scripts name
        self._todo: deque[tuple[str, Where | None]] = deque()  # a file to follow; with Where, also read as a config
        self.found: set[str] = set()

    def run(self) -> None:
        """The root's configs ahead of those of other folders: what they reach is read the way it was before the
        search looked into other folders, so nothing it protected then is lost."""
        for nested in (False, True):
            self._nested = nested
            for package in self._packages:
                if ("/" in package) is nested:
                    self._package(package)
            for name in self._names:
                if ("/" in name) is nested:
                    folder = self._package_of(name)
                    self._config(name, Where((folder,), self._script_roots.get(folder, ())))
            self._follow()

    def _follow(self) -> None:
        while self._todo:
            path, where = self._todo.popleft()
            if path not in self.found:
                if len(self.found) >= MAX_FILES:
                    raise Stopped("files")
                self.found.add(path)
                if where is None or not self._nested:  # a config of another folder is read once, as a config
                    self._code(path)
            if where is not None:
                self._config(path, where)

    def _package_of(self, path: str) -> str:
        folder = posixpath.dirname(path)
        while folder not in self._package_folders:
            folder = posixpath.dirname(folder)
        return folder

    def _edges(self, source: str, reading: str, refs: Iterable[Ref], folders: list[str]) -> Iterator[Edge]:
        for ref in refs:
            for target in self._lookup.targets(ref, folders):
                edge = Edge(source, target, reading, ref)
                if self._seen is not None:
                    self._seen(edge)
                yield edge

    def _folders(self, where: Where, here: str) -> list[str]:
        self._lookup.count(len(where.named) * (len(where.bases) + 1))
        return where.folders(here)

    def _package(self, path: str) -> None:
        if (text := self._lookup.text(path)) is None:
            return
        folder = posixpath.dirname(path)
        package = package_json(text)
        named = package.get("scripts")
        scripts = [v for v in named.values() if isinstance(v, str)] if isinstance(named, dict) else []
        self._script_roots[folder] = tuple(dict.fromkeys(r for s in scripts for r in config_scripts.roots(s)))
        for script in dict.fromkeys(scripts):
            self._script(path, folder, script)
        opts = posixpath.join(folder, MOCHA_OPTS)
        if (flags := self._lookup.text(opts)) is not None:
            self._script(opts, folder, flags)
        refs, roots = package_values(package)
        where = Where((folder,), (*roots, *self._script_roots[folder]))
        fields = " ".join(f"{k}:" for name in PACKAGE_FIELDS if isinstance(f := package.get(name), dict) for k in f)
        for edge in self._edges(path, FIELD, refs, self._folders(where, folder)):
            self._todo.append((edge.target, where if _NAMES_CONFIGS.search(fields) else None))

    def _script(self, source: str, folder: str, script: str) -> None:
        """The files one command line names, from the package's folder and from each folder it changes to."""
        moves = [posixpath.normpath(posixpath.join(folder, m)) for m in config_scripts.moves(script)]
        moves = ["" if m == "." else m for m in moves if not m.startswith(("..", "/"))]
        where = Where((folder, *moves), self._script_roots.get(folder, ()))
        folders = self._folders(where, folder)
        # `rollup -c x` and `eslint --config x` name no runner config. The root's are followed all the same, as before.
        runner = not folder or _RUNNER.search(script) is not None
        configs = [Ref(v) for v in config_scripts.configs(script) if runner]
        for edge in self._edges(source, SCRIPT_CONFIG, configs, folders):
            self._todo.append((edge.target, where))
        for edge in self._edges(source, SCRIPT_LOAD, script_loads(script), folders):
            if edge.target.endswith(".opts"):
                self._flags(edge.target, folder)
            self._todo.append((edge.target, None))

    def _flags(self, path: str, folder: str) -> None:
        """The files an options file named by `mocha --opts` names."""
        if path not in self._configs and (text := self._lookup.text(path)) is not None:
            self._configs[path] = None
            self._script(path, folder, text)

    def _config(self, path: str, where: Where) -> None:
        if path not in self._configs:
            readable = path.endswith(_CONFIG_SUFFIXES) and posixpath.basename(path) != PACKAGE  # _package reads it
            text = self._lookup.text(path) if readable else None
            self._configs[path] = self._read_config(path, text) if text is not None else None
        config = self._configs[path]
        if config is None:
            return
        here = posixpath.dirname(path)
        where = Where(where.bases, tuple(dict.fromkeys((*config.roots, *where.named))), where.start)
        new = [f for f in self._folders(where, here) if f not in config.tried]
        if not new:
            return
        config.tried.update(new)
        below = Where(tuple(dict.fromkeys((here, *where.bases))), where.named, start=False)
        for edge in self._edges(path, CONFIG, config.refs, list(dict.fromkeys((here, *new)))):
            as_config = (edge.ref.nearest and (where.start or config.is_base)) or config.names_configs
            self._todo.append((edge.target, below if as_config else None))

    def _read_config(self, path: str, text: str) -> _Config:
        names_configs = ".workspace." in posixpath.basename(path) or _NAMES_CONFIGS.search(text) is not None
        is_base = _is_config(path) or _RUNS_FILES.search(text) is not None
        roots = config_roots(text, self._lookup.count)  # counted while they are collected: a text may hold millions
        return _Config(tuple(config_values(path, text)), tuple(roots), names_configs, is_base)

    def _code(self, path: str) -> None:
        if not is_code(path) or (text := self._lookup.text(path)) is None:
            return
        far = () if self._nested else ("",)  # `./src` in packages/a is not the root's src/
        folders = list(dict.fromkeys((posixpath.dirname(path), self._package_of(path), *far)))
        self._todo.extend((edge.target, None) for edge in self._edges(path, CODE, code_values(text), folders))


def is_code(path: str) -> bool:
    """A JS or TS file (what a runner can load)."""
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
    refs = [Ref(v, index=True, nearest=True) for v in imports(text)]
    return list(dict.fromkeys([*refs, *(Ref(v, index=v in files) for v in read_all(body))]))


def code_values(text: str) -> list[Ref]:
    """Every relative string of a followed source file, and the paths it builds from literal parts."""
    imported = set(imports(text))
    relative = [v for v in (*strings(text), *segments(text)) if v.startswith(".")]
    refs = [Ref(v, index=True, nearest=v in imported) for v in relative]
    return list(dict.fromkeys([*refs, *(Ref(v, index=True) for v in joined(text))]))


def config_roots(text: str, count: Callable[[int], None]) -> list[str]:
    """Each literal `rootDir` or `root` of a config. `count` is told the work of each option, and may stop it."""
    roots: dict[str, None] = {}
    for part in option_values(text, _ROOT_OPTION):
        pieces = (*segments(part), *joined(part))
        count(1 + len(pieces) + len(part) // 10)
        roots.update(dict.fromkeys(pieces))
    return list(roots)


def package_values(package: dict[str, object]) -> tuple[list[Ref], list[str]]:
    """The values of a package.json's runner fields, and the root folders they name."""
    fields = [value for name in PACKAGE_FIELDS if (value := package.get(name)) is not None]
    refs = [Ref(v, index=index and _pathlike(v)) for value in fields for v, index in _walk(value)]
    roots = [v["rootDir"] for v in fields if isinstance(v, dict) and isinstance(v.get("rootDir"), str)]
    return list(dict.fromkeys(refs)), roots


def script_loads(script: str) -> list[Ref]:
    return [Ref(v, index=_pathlike(v)) for v in config_scripts.loads(script)]


def imports(text: str) -> list[str]:
    """The module names a file imports (`require`, `import(...)`, `import ... from`)."""
    return [next(g for g in m.groups() if g is not None) for m in _IMPORT.finditer(text)]


def _walk(field_value: object) -> Iterator[tuple[str, bool]]:
    """Every string of a package.json field, and whether it may name a folder's index file (no alias may). Without
    recursion: how deep a value nests is up to the repository."""
    todo = [(field_value, True)]
    while todo:
        value, index = todo.pop()
        if isinstance(value, str):
            yield value, index
        elif isinstance(value, dict):
            kept = [(k, v) for k, v in value.items() if k not in DIR_OPTIONS]
            # jest `transform` keys are patterns, values are paths: both are tried.
            yield from ((k, False) for k, _ in kept)
            todo += [(v, index and k not in ("alias", "moduleNameMapper")) for k, v in reversed(kept)]
        elif isinstance(value, list):
            todo += [(item, index) for item in reversed(value)]
