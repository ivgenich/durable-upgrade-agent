"""The pytest plugin modules the head tree names, so the auto rule can send a patch that edits one to a person.

A plugin module runs hooks around every test, like a conftest, but its path looks like source. pytest loads repo
plugins named in four places, and each is read here from the head tree, never imported or run:
  the test command and the config's `addopts`   `-p NAME` or `-pNAME` (not `-p no:NAME`): pytest.ini `[pytest]`,
                                                tox.ini `[pytest]`, setup.cfg `[tool:pytest]`, pyproject.toml
                                                `[tool.pytest.ini_options]` and `[tool.pytest]`
  every conftest.py                             `pytest_plugins = "a"` or a list or tuple of strings
  pyproject.toml                                `[project.entry-points.pytest11]` (`mod` or `mod:attr`)
A value this cannot read as plain strings (`pytest_plugins` built by code, a conftest that does not parse, an
addopts that does not split, too many conftests) makes the result unresolved, and the rule fails closed.

Not covered: a plugin that another plugin or a conftest loads by other means (`config.pluginmanager.register`,
`import_plugin`, an import inside a hook). Those are source files the plugin imports: the limit on source files in
docs/THREAT_MODEL.md, "The auto rule (off)", applies to them.
"""

import ast
import configparser
import shlex
import tomllib
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ddra.security.pytest_config import INI_SECTIONS, MAX_CONFTESTS, conftests
from ddra.verification.collected import dotted_tails


@dataclass(frozen=True)
class Named:
    modules: frozenset[str]
    unresolved: bool


def named(root: Path, test_cmd: str) -> Named:
    modules: set[str] = set()
    doc = _pyproject(root)
    options, unresolved = _addopts(root, doc)
    unresolved |= doc is None
    for words in [test_cmd, *options]:
        try:
            modules |= _dash_p(shlex.split(words) if isinstance(words, str) else words)
        except ValueError:
            unresolved = True
    found = conftests(root)
    unresolved |= len(found) >= MAX_CONFTESTS
    for text in found.values():
        names = _pytest_plugins(text)
        if names is None:
            unresolved = True
        else:
            modules |= names
    modules |= _entry_points(doc or {})
    return Named(frozenset(modules), unresolved)


def touched(paths: Iterable[str], modules: Iterable[str]) -> list[str]:
    """The paths that are one of `modules`, or a module inside one of them."""
    names = set(modules)
    return sorted(p for p in paths if any(t == m or t.startswith(m + ".") for t in dotted_tails(p) for m in names))


def _dash_p(argv: list[str]) -> set[str]:
    found: set[str] = set()
    for i, word in enumerate(argv):
        value = argv[i + 1] if word == "-p" and i + 1 < len(argv) else word[2:] if word.startswith("-p") else None
        if word.startswith("--") or value is None or value.startswith("no:") or not value:
            continue
        found.add(value)
    return found


def _addopts(root: Path, doc: dict[str, Any] | None) -> tuple[list[str | list[str]], bool]:
    """Every addopts value, and whether a config file could not be read."""
    found: list[str | list[str]] = []
    unresolved = False
    for name, section in INI_SECTIONS:
        path = root / name
        if not path.is_file() or path.is_symlink():
            continue
        parser = configparser.RawConfigParser(strict=False)
        try:
            parser.read_string(path.read_text(errors="replace"))
        except configparser.Error:
            unresolved = True
            continue
        if parser.has_option(section, "addopts"):
            found.append(parser.get(section, "addopts"))
    tool = (doc or {}).get("tool")
    pytest = tool.get("pytest") if isinstance(tool, dict) else None
    for table in (pytest.get("ini_options") if isinstance(pytest, dict) else None, pytest):
        value = table.get("addopts") if isinstance(table, dict) else None
        if isinstance(value, str):
            found.append(value)
        elif isinstance(value, list):
            found.append([str(v) for v in value])
    return found, unresolved


def _pytest_plugins(text: bytes) -> set[str] | None:
    """The names a conftest's `pytest_plugins` lists; None when it is set but not as plain strings."""
    try:
        tree = ast.parse(text)
    except SyntaxError, ValueError:
        return None
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            targets = node.targets
        elif isinstance(node, ast.AnnAssign | ast.AugAssign):
            targets = [node.target]
        else:
            continue
        if not any(isinstance(t, ast.Name) and t.id == "pytest_plugins" for t in targets):
            continue
        value = getattr(node, "value", None)
        items = value.elts if isinstance(value, ast.List | ast.Tuple) else [value]
        if not all(isinstance(i, ast.Constant) and isinstance(i.value, str) for i in items):
            return None
        found |= {i.value for i in items if isinstance(i, ast.Constant) and isinstance(i.value, str)}
    return found


def _pyproject(root: Path) -> dict[str, Any] | None:
    """The parsed pyproject.toml ({} when there is none), or None when it does not parse."""
    path = root / "pyproject.toml"
    if not path.is_file() or path.is_symlink():
        return {}
    try:
        return tomllib.loads(path.read_text())
    except tomllib.TOMLDecodeError, UnicodeDecodeError:
        return None


def _entry_points(doc: dict[str, Any]) -> set[str]:
    project = doc.get("project")
    points = project.get("entry-points") if isinstance(project, dict) else None
    table = points.get("pytest11") if isinstance(points, dict) else None
    if not isinstance(table, dict):
        return set()
    return {str(v).split(":", 1)[0].strip() for v in table.values()}
