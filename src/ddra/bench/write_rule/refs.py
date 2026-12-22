"""How the runner configs of a tree reach each file they protect: config_refs' search again, with the reason for
each step kept. graph() raises unless it reaches exactly the files config_refs protects, so the reasons are the
rule's own. `reach` can leave some kinds of reference out, to count what a changed rule would still protect."""

import re
from collections import deque
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass

from ddra.ecosystems.npm import config_refs
from ddra.ecosystems.npm.config_refs import PACKAGE, Reader, Ref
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


def _edges(read: Reader, source: str, refs: Iterable[tuple[Ref, str]], roots: list[str] | None = None) -> list[Edge]:
    return [Edge(t, kind) for ref, kind in refs for t in config_refs.targets(read, source, [ref], roots)]


def _config_edges(read: Reader, name: str, text: str, scripts: list[str]) -> list[Edge]:
    imports = set(config_refs._imports(text))
    rest = set(config_refs.config_values(name, _drop_entry(text)))

    def kind(ref: Ref) -> str:
        return CONFIG_IMPORT if ref.value in imports else CONFIG_VALUE if ref in rest else BUILD_ENTRY

    roots = config_refs.config_roots(name, text, scripts)
    return _edges(read, name, [(r, kind(r)) for r in config_refs.config_values(name, text)], roots)


def _kind(value: str, imports: list[str], type_only: set[str]) -> str:
    if value in imports:
        return TYPE_IMPORT if value in type_only else IMPORT
    return BARE_DOT if value.strip().rstrip("/") in (".", "..") else OTHER_STRING


def _code_edges(read: Reader, name: str, text: str) -> list[Edge]:
    imports = config_refs._imports(text)
    typed = _TYPE_IMPORT.findall(text)
    type_only = {v for v in typed if typed.count(v) >= imports.count(v)}
    return _edges(read, name, [(r, _kind(r.value, imports, type_only)) for r in config_refs.code_values(text)])


def graph(read: Reader) -> Graph:
    """The files each config and each followed file names, with the kind of every reference."""
    out: dict[str, tuple[Edge, ...]] = {}
    package = config_refs._text(read, PACKAGE)
    named: list[str] = []
    scripts: list[str] = []
    if package is not None:
        scripts = config_refs._scripts(package)
        named = config_refs.script_configs(read, scripts)
        values, roots = config_refs.package_values(package, scripts)
        in_package = _edges(read, PACKAGE, [(r, CONFIG_VALUE) for r in values], roots)
        out[PACKAGE] = (*(Edge(n, SCRIPT_CONFIG) for n in named), *in_package)
    for name in dict.fromkeys((*config_refs.CONFIG_FILES, *named)):
        if (text := config_refs._text(read, name)) is not None:
            out[name] = tuple(_config_edges(read, name, text, scripts))
    todo = deque(e.target for edges in out.values() for e in edges)
    while todo:
        path = todo.popleft()
        if path in out:
            continue
        text = config_refs._text(read, path) if config_refs.is_code(path) else None
        out[path] = tuple(_code_edges(read, path, text)) if text is not None else ()
        todo.extend(e.target for e in out[path])
    found = config_refs.scan(read)
    if not found.complete or set(reach(out)) != found.paths:
        raise ValueError("the graph does not reach the files config_refs protects")
    return out


def reach(found: Graph, without: Collection[str] = (), steps: int | None = None) -> dict[str, str]:
    """path -> the file that names it, for every file the configs reach, nearest references before far ones.
    `without`: kinds of reference to leave out. `steps`: 1 is only what a config names itself."""
    configs = [name for name in found if name == PACKAGE or name in config_refs.CONFIG_FILES]
    scripts = [e.target for e in found.get(PACKAGE, ()) if e.kind == SCRIPT_CONFIG]
    parent = dict.fromkeys(scripts, PACKAGE)
    layer = list(dict.fromkeys((*configs, *scripts)))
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
