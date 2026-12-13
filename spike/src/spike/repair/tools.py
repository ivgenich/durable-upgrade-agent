"""Tool schemas (strict) and the dispatcher. Every input is validated in code before it runs."""

import json
import re
from typing import Any

from spike.repair.checks import CheckRunner
from spike.repair.workspace import PolicyError, Workspace


def _schema(props: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {"type": "object", "properties": props, "required": required, "additionalProperties": False}


TOOLS: list[dict[str, Any]] = [
    {"name": "list_files", "strict": True,
     "description": "List repository files under a directory (node_modules and .git excluded).",
     "input_schema": _schema({"directory": {"type": "string"}}, ["directory"])},
    {"name": "read_file", "strict": True,
     "description": "Read a file. Paths are relative to the repository root. node_modules/<pkg>/... is readable.",
     "input_schema": _schema({"path": {"type": "string"}}, ["path"])},
    {"name": "search_code", "strict": True,
     "description": "Regex search over repository source files (not node_modules). Returns up to 50 matches.",
     "input_schema": _schema({"pattern": {"type": "string"}}, ["pattern"])},
    {"name": "edit_file", "strict": True,
     "description": "Replace old_string with new_string in a file. old_string must occur exactly once. "
                    "package.json, lockfiles, .npmrc, CI and git files cannot be edited.",
     "input_schema": _schema({"path": {"type": "string"}, "old_string": {"type": "string"},
                              "new_string": {"type": "string"}}, ["path", "old_string", "new_string"])},
    {"name": "run_tests", "strict": True,
     "description": "Run the project's test command on the current files, offline. Returns exit code and output.",
     "input_schema": _schema({}, [])},
]


def _search(ws: Workspace, pattern: str) -> str:
    regex = re.compile(pattern)
    hits = []
    for rel in ws.list_files("."):
        for n, line in enumerate(ws.read_file(rel).splitlines(), 1):
            if regex.search(line):
                hits.append(f"{rel}:{n}: {line.strip()[:200]}")
                if len(hits) >= 50:
                    return "\n".join(hits)
    return "\n".join(hits) or "no matches"


def execute(name: str, args: dict[str, Any], ws: Workspace, checks: CheckRunner) -> tuple[str, bool]:
    """Return (content, is_error)."""
    try:
        match name:
            case "list_files":
                return "\n".join(ws.list_files(args["directory"])), False
            case "read_file":
                return ws.read_file(args["path"]), False
            case "search_code":
                return _search(ws, args["pattern"]), False
            case "edit_file":
                return ws.edit_file(args["path"], args["old_string"], args["new_string"]), False
            case "run_tests":
                rc, out = checks.run_tests()
                return json.dumps({"exit_code": rc, "output_tail": out}), False
            case _:
                return f"unknown tool {name}", True
    except (PolicyError, FileNotFoundError, IsADirectoryError, re.error, KeyError) as exc:
        return f"{type(exc).__name__}: {exc}", True
