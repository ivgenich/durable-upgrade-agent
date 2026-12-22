"""Which base files a value in a runner config, a script or a setup file may name.

Which file a runner takes depends on its settings, so every file a value fits counts: with any suffix, the TypeScript
source of a .js name, a folder's index file, and the entry file of a folder that has its own package.json. Every try
is counted: a search that needs more than MAX_LOOKUPS stops (Stopped), and its caller fails closed.
"""

import json
import posixpath
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass

from ddra.ecosystems.npm.config_readings import MAX_PATH

Reader = Callable[[str], bytes | None]

PACKAGE = "package.json"
SUFFIXES = ("", ".js", ".cjs", ".mjs", ".ts", ".cts", ".mts", ".jsx", ".tsx", ".json")
INDEX = tuple(f"/index{s}" for s in SUFFIXES if s)
CODE_SUFFIXES = tuple(s for s in SUFFIXES if s and s != ".json")
COMPILED = (".js", ".jsx", ".mjs", ".cjs")  # TypeScript code imports ./h.js and means ./h.ts
MAIN_FIELDS = ("main", "module", "browser")  # what loading a folder may run (browser: only when it is one path)
MAX_LOOKUPS = 3_000_000  # names tried in one search, each value in each folder it may be relative to
_GLOB = set("*?{}[]!")


@dataclass(frozen=True, slots=True)
class Ref:
    """One value that may name a file. `index`: it may also name a folder's index file. `nearest`: an import, which
    is looked up next to its file; the package's folder counts only when nothing is there."""

    value: str
    index: bool = False
    nearest: bool = False


class Stopped(Exception):  # noqa: N818 - not an error: the search ends here and its caller fails closed
    """The search reached a limit. `limit` says which one (config_refs.Protection.stopped)."""

    def __init__(self, limit: str) -> None:
        super().__init__(limit)
        self.limit = limit


def package_json(data: bytes) -> dict[str, object]:
    try:
        found = json.loads(data.decode("utf-8", "replace"))
    except ValueError, RecursionError:
        return {}
    return found if isinstance(found, dict) else {}


class Lookup:
    """The lookups of one search, counted and remembered."""

    def __init__(self, read: Reader) -> None:
        self._read = read
        self._known: dict[tuple[str, bool, bool], tuple[str, ...]] = {}
        self._tries = 0

    def count(self, tries: int) -> None:
        self._tries += tries
        if self._tries > MAX_LOOKUPS:
            raise Stopped("lookups")

    def targets(self, ref: Ref, folders: Iterable[str]) -> Iterator[str]:
        """Every base file `ref` may name from `folders`, the nearest one ahead."""
        value = ref.value.replace("<rootDir>/", "").strip().lstrip("/")
        if not value or len(value) > MAX_PATH or _GLOB & set(value) or value.startswith("node:") or "://" in value:
            return
        whole = ref.nearest or value.strip("./") != ""  # `name.split(".")` is no import: it loads no package
        for folder in folders:
            self.count(1)
            path = posixpath.normpath(posixpath.join(folder, value))
            key = (path, ref.index, whole)
            if (hits := self._known.get(key)) is None:
                hits = self._known[key] = tuple(self._existing(path, ref.index, whole))
            yield from hits
            if hits and ref.nearest and path != ".":
                return

    def _existing(self, path: str, index: bool, whole: bool) -> list[str]:
        if path == ".." or path.startswith(("../", "node_modules/")) or "/node_modules/" in path:
            return []
        # "." is the repo root: `require('..')` in a folder below it.
        names = self._names(path, index) if path != "." else [i[1:] for i in INDEX if index and whole]
        if index and whole:
            names += self._entry("" if path == "." else path)
        self.count(len(names))
        return [name for name in dict.fromkeys(names) if self._read(name) is not None]

    @staticmethod
    def _names(path: str, index: bool) -> list[str]:
        names = [path + s for s in SUFFIXES]
        if path.endswith(COMPILED):
            names += [path.rpartition(".")[0] + s for s in CODE_SUFFIXES]
        if index:
            names += [path + i for i in INDEX]
        return names

    def _entry(self, folder: str) -> list[str]:
        """The files a folder's own package.json names as its entry."""
        data = self._read(posixpath.join(folder, PACKAGE))
        if data is None:
            return []
        package = package_json(data)
        entries = [v for field in MAIN_FIELDS if isinstance(v := package.get(field), str) and 0 < len(v) <= MAX_PATH]
        paths = [posixpath.normpath(posixpath.join(folder, v.lstrip("/"))) for v in entries]
        return [n for p in paths if p != "." and not p.startswith("..") for n in self._names(p, index=True)]
