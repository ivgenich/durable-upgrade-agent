"""How the runner configs of a tree reach each file they protect: config_refs' own search, with the reason for each
step kept. graph() raises unless it reaches exactly the files config_refs protects. `reach` can leave some kinds of
reference out, to count what a changed rule would still protect."""

import posixpath
import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass

from ddra.ecosystems.npm import config_refs
from ddra.ecosystems.npm.config_lookup import Lookup, Reader, Ref
from ddra.ecosystems.npm.config_strings import OptionDropper

SCRIPT_CONFIG = "script_config"  # a config named on a package.json script's command line
CONFIG_IMPORT = "config_import"
CONFIG_VALUE = "config_value"
BUILD_ENTRY = "build_entry"  # a config value found only under a key `entry` (vite build.lib.entry)
IMPORT = "import"
TYPE_IMPORT = "type_import"  # named only by `import type` or `export type`
BARE_DOT = "bare_dot"  # a string "." or ".." that is no import, such as name.split(".")
OTHER_STRING = "other_string"  # any other relative string: jest.mock("./x"), a path, a word that looks like one

_TYPE_IMPORT = re.compile(r"""\b(?:import|export)\s+type\s+[^"'`;=]*?\bfrom\s*["']([^"'\n]+)["']""")
_drop_entry = OptionDropper(("entry",))


@dataclass(frozen=True, slots=True)
class Edge:
    target: str
    kind: str


Graph = Mapping[str, tuple[Edge, ...]]


class _Kinds:
    """The kind of each reference the search reports, from the text it was read from."""

    def __init__(self, read: Reader) -> None:
        self._read = read
        self._texts: dict[str, tuple[set[str], set[str]]] = {}  # source -> (imports, imports only for types)
        self._rest: dict[str, set[Ref]] = {}  # config -> its values without the keys `entry`

    def _text(self, path: str) -> str:
        return (self._read(path) or b"").decode("utf-8", "replace")

    def _imports(self, source: str) -> tuple[set[str], set[str]]:
        if source not in self._texts:
            text = self._text(source)
            named, typed = config_refs.imports(text), _TYPE_IMPORT.findall(text)
            self._texts[source] = set(named), {v for v in typed if typed.count(v) >= named.count(v)}
        return self._texts[source]

    def of(self, edge: config_refs.Edge) -> str:
        value = edge.ref.value
        if edge.reading == config_refs.CODE:
            return _kind(value, *self._imports(edge.source))
        if edge.reading != config_refs.CONFIG:
            return SCRIPT_CONFIG if edge.reading == config_refs.SCRIPT_CONFIG else CONFIG_VALUE
        if value in self._imports(edge.source)[0]:
            return CONFIG_IMPORT
        if edge.source not in self._rest:
            text = _drop_entry(self._text(edge.source))
            self._rest[edge.source] = set(config_refs.config_values(edge.source, text))
        return CONFIG_VALUE if edge.ref in self._rest[edge.source] else BUILD_ENTRY


def _kind(value: str, imports: set[str], type_only: set[str]) -> str:
    if value in imports:
        return TYPE_IMPORT if value in type_only else IMPORT
    return BARE_DOT if value.strip().rstrip("/") in (".", "..") else OTHER_STRING


def code_targets(read: Reader, name: str, text: str) -> list[str]:
    """The repo files one source file names, with the search's own reading."""
    lookup, folders = Lookup(read), list(dict.fromkeys((posixpath.dirname(name), "")))
    return [t for ref in config_refs.code_values(text) for t in lookup.targets(ref, folders)]


def graph(read: Reader, files: Collection[str]) -> Graph:
    """The files each config and each followed file names, with the kind of every reference."""
    kinds = _Kinds(read)
    out: dict[str, dict[Edge, None]] = {}

    def seen(edge: config_refs.Edge) -> None:
        out.setdefault(edge.source, {})[Edge(edge.target, kinds.of(edge))] = None

    found = config_refs.scan(read, files, seen)
    edges = {source: tuple(targets) for source, targets in out.items()}
    if not found.complete or set(reach(edges)) != found.paths:
        raise ValueError("the graph does not reach the files config_refs protects")
    return edges


def reach(found: Graph, without: Collection[str] = (), steps: int | None = None) -> dict[str, str]:
    """path -> the file that names it, for every file the configs reach, nearest references before far ones.
    `without`: kinds of reference to leave out. `steps`: 1 is only what a config names itself."""
    starts = [name for name in found if config_refs.is_start(name)]
    parent = {e.target: name for name in starts for e in found[name] if e.kind == SCRIPT_CONFIG}
    layer = list(dict.fromkeys((*starts, *parent)))
    depth = 0
    while layer and (steps is None or depth < steps):
        depth += 1
        following: list[str] = []
        for source in layer:
            for edge in found.get(source, ()):
                if edge.kind not in without and edge.target not in parent:
                    parent[edge.target] = source
                    following.append(edge.target)
        layer = following
    return parent


def chain(parent: Mapping[str, str], path: str) -> list[str]:
    """The files from `path` back to the config that starts the search."""
    out = [path]
    while (source := parent.get(out[-1])) is not None and source not in out:
        out.append(source)
    return out
