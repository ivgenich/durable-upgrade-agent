"""The bump PR must not change what our test command runs: the pytest twin of scripts_check.

`python -m pytest` reads its configuration from the repository: `[tool.pytest.ini_options]` / `[tool.pytest]` in
pyproject.toml, pytest.ini, `[pytest]` in tox.ini, `[tool:pytest]` in setup.cfg, and every conftest.py (fixtures and
hooks that run around every test). Any difference between base and head goes to a human (`pytest_config_changed`).
So does a change to what picks the interpreter or the installer's behaviour: `requires-python` (`engines_changed`),
`[tool.uv]`, `.python-version`, `uv.toml`, `pip.conf` (`python_config_changed`); the install ignores those files, but
a bump PR has no reason to touch them. Never raises.
"""

import configparser
import os
import tomllib
from pathlib import Path
from typing import Any

from ddra.security.reasons import Finding, Reason

_SKIP_DIRS = frozenset({".git", "node_modules", ".venv", "venv", "__pycache__", ".tox", ".nox"})
INI_SECTIONS = (("pytest.ini", "pytest"), ("tox.ini", "pytest"), ("setup.cfg", "tool:pytest"))
CONFIG_FILES = (".python-version", "uv.toml", "pip.conf")
MAX_CONFTESTS = 500


def _read(path: Path) -> bytes | None:
    return path.read_bytes() if path.is_file() and not path.is_symlink() else None


def _pyproject(root: Path) -> dict[str, Any]:
    data = _read(root / "pyproject.toml")
    try:
        return tomllib.loads(data.decode("utf-8")) if data else {}
    except (tomllib.TOMLDecodeError, UnicodeDecodeError):
        return {"__unreadable__": data}


def _tool(doc: dict[str, Any], name: str) -> object:
    tool = doc.get("tool")
    return tool.get(name) if isinstance(tool, dict) else None


def _requires_python(doc: dict[str, Any]) -> object:
    project = doc.get("project")
    return project.get("requires-python") if isinstance(project, dict) else None


def _ini_section(path: Path, section: str) -> object:
    data = _read(path)
    if data is None:
        return None
    parser = configparser.RawConfigParser(strict=False)
    try:
        parser.read_string(data.decode("utf-8", errors="replace"))
    except configparser.Error:
        return data  # unreadable: compare the bytes
    return dict(parser.items(section)) if parser.has_section(section) else None


def conftests(root: Path) -> dict[str, bytes]:
    found: dict[str, bytes] = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in _SKIP_DIRS)
        if "conftest.py" in filenames and len(found) < MAX_CONFTESTS:
            path = Path(dirpath) / "conftest.py"
            found[path.relative_to(root).as_posix()] = _read(path) or b""
    return found


def check(base: Path, head: Path) -> list[Finding]:
    findings: list[Finding] = []
    base_doc, head_doc = _pyproject(base), _pyproject(head)
    if base_doc.get("__unreadable__") != head_doc.get("__unreadable__"):
        findings.append(Finding(Reason.PYTEST_CONFIG_CHANGED, "pyproject.toml", "pyproject.toml is not readable TOML"))
    if _tool(base_doc, "pytest") != _tool(head_doc, "pytest"):
        findings.append(Finding(Reason.PYTEST_CONFIG_CHANGED, "pyproject.toml", "[tool.pytest] changed"))
    if _requires_python(base_doc) != _requires_python(head_doc):
        detail = f"requires-python {_requires_python(base_doc)!r} -> {_requires_python(head_doc)!r}"
        findings.append(Finding(Reason.ENGINES_CHANGED, "pyproject.toml", detail))
    if _tool(base_doc, "uv") != _tool(head_doc, "uv"):
        findings.append(Finding(Reason.PYTHON_CONFIG_CHANGED, "pyproject.toml", "[tool.uv] changed"))
    for name, section in INI_SECTIONS:
        if _ini_section(base / name, section) != _ini_section(head / name, section):
            findings.append(Finding(Reason.PYTEST_CONFIG_CHANGED, name, f"[{section}] changed"))
    for name in CONFIG_FILES:
        if _read(base / name) != _read(head / name):
            findings.append(Finding(Reason.PYTHON_CONFIG_CHANGED, name, f"{name} added, changed or removed"))
    old, new = conftests(base), conftests(head)
    for path in sorted(set(old) | set(new)):
        if old.get(path) != new.get(path):
            findings.append(Finding(Reason.PYTEST_CONFIG_CHANGED, path, "conftest.py added, changed or removed"))
    if len(new) >= MAX_CONFTESTS:
        detail = f"{MAX_CONFTESTS}+ conftest.py files; not all were compared"
        findings.append(Finding(Reason.WORKSPACE_SCAN_INCOMPLETE, "conftest.py", detail))
    return findings
