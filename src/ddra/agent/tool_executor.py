"""Run one tool call against the canonical tree. Pure in-memory and deterministic, except run_tests.

Because file tools only read and edit the in-memory tree, a replayed workflow that feeds the same recorded
model turns rebuilds the exact same tree without re-running anything. run_tests goes through `run_check`,
which the workflow makes a durable step.
"""

import json
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ddra.agent.tool_schemas import TOOL_NAMES
from ddra.sandbox import path_policy
from ddra.sandbox.canonical_tree import CanonicalTree, StaleEditError
from ddra.sandbox.checks import CheckResult
from ddra.sandbox.path_policy import PolicyError

MAX_RESULT_CHARS = 40_000
MAX_SEARCH_HITS = 50
MAX_PATTERN_LEN = 200
MAX_QUANTIFIERS = 8
MAX_LINE_SEARCH = 2_000  # characters of each line the regex sees
SEARCH_BUDGET_S = 2.0
RunCheck = Callable[[], CheckResult]


@dataclass(frozen=True)
class ToolResult:
    content: str
    is_error: bool = False


def _invalid(args: dict[str, Any], *keys: str) -> str | None:
    for key in keys:
        if not isinstance(args.get(key), str):
            return f"missing or non-string argument: {key}"
    return None


def _list(tree: CanonicalTree, directory: str) -> str:
    prefix = directory.strip("./").rstrip("/")
    files = [f for f in tree.list_files() if not prefix or f == prefix or f.startswith(prefix + "/")]
    return "\n".join(files[:500]) or "no files"


def unsafe_regex(pattern: str) -> str | None:
    """Why `pattern` could backtrack catastrophically, or None. Conservative: a quantified group that itself holds
    a quantifier or an alternation ((a+)+, (a|a)*), a backreference, or many quantifiers."""
    stack: list[bool] = []  # per open group: does it hold a quantifier or `|`?
    quantifiers = 0
    i, n = 0, len(pattern)
    while i < n:
        c = pattern[i]
        if c == "\\":
            if pattern[i + 1 : i + 2] in set("123456789"):
                return "backreferences are not supported"
            i += 2
            continue
        if c == "[":
            j = i + 1 + (pattern[i + 1 : i + 2] == "^")
            j += pattern[j : j + 1] == "]"
            while j < n and pattern[j] != "]":
                j += 2 if pattern[j] == "\\" else 1
            i = j + 1
            continue
        if c == "(":
            if pattern.startswith("(?P=", i):
                return "backreferences are not supported"
            stack.append(False)
        elif c == ")" and stack:
            inner = stack.pop()
            if i + 1 < n and pattern[i + 1] in "*+?{" and inner:
                return "a repeated group that contains a repetition or alternation"
            if stack:
                stack[-1] = stack[-1] or inner
        elif c in "*+{" or (c == "?" and i > 0 and pattern[i - 1] not in "(*+?}"):
            quantifiers += 1
            if stack:
                stack[-1] = True
        elif c == "|" and stack:
            stack[-1] = True
        i += 1
    if quantifiers > MAX_QUANTIFIERS:
        return f"more than {MAX_QUANTIFIERS} repetitions"
    return None


def _search(tree: CanonicalTree, pattern: str) -> str:
    if len(pattern) > MAX_PATTERN_LEN:
        raise PolicyError(f"pattern longer than {MAX_PATTERN_LEN} characters")
    why = unsafe_regex(pattern)
    note = f"(pattern searched as plain text: {why})\n" if why else ""
    regex = re.compile(re.escape(pattern) if why else pattern)

    def matches(line: str) -> bool:
        return regex.search(line[:MAX_LINE_SEARCH]) is not None

    deadline = time.monotonic() + SEARCH_BUDGET_S
    hits: list[str] = []
    for rel in tree.list_files():
        text = tree.read(rel).content.decode(errors="replace")
        for n, line in enumerate(text.splitlines(), 1):
            if time.monotonic() > deadline:
                return note + "\n".join([*hits, f"(search stopped after {SEARCH_BUDGET_S}s; results incomplete)"])
            if matches(line):
                hits.append(f"{rel}:{n}: {line.strip()[:200]}")
                if len(hits) >= MAX_SEARCH_HITS:
                    return note + "\n".join(hits)
    return note + ("\n".join(hits) or "no matches")


def _edit(tree: CanonicalTree, path: str, old: str, new: str) -> str:
    current = tree.read(path)
    text = current.content.decode()
    count = text.count(old)
    if count != 1:
        raise PolicyError(f"old_string must occur exactly once in {current.path}; found {count}")
    tree.write(current.path, text.replace(old, new, 1).encode(), before_sha256=current.sha256)
    return f"edited {current.path}"


def refused_edit(name: str, args: dict[str, Any]) -> str | None:
    """For an edit_file call on a path the write allowlist refuses (or an invalid path such as `../x` or `~/.npmrc`):
    that path, normalised when possible. None for every other call. Pure: decided from the path alone, before (and
    whether or not) the edit itself fails for another reason, such as the file not existing."""
    path = args.get("path")
    if name != "edit_file" or not isinstance(path, str):
        return None
    try:
        rel = path_policy.normalize(path)
    except PolicyError:
        return path
    return rel if path_policy.write_refusal(rel) is not None else None


def execute(name: str, args: dict[str, Any], tree: CanonicalTree, run_check: RunCheck) -> ToolResult:
    if name not in TOOL_NAMES:
        return ToolResult(f"unknown tool {name}", is_error=True)
    required = {
        "list_files": ("directory",),
        "read_file": ("path",),
        "search_code": ("pattern",),
        "edit_file": ("path", "old_string", "new_string"),
        "run_tests": (),
    }[name]
    if problem := _invalid(args, *required):
        return ToolResult(problem, is_error=True)
    try:
        match name:
            case "list_files":
                out = _list(tree, args["directory"])
            case "read_file":
                out = tree.read(args["path"]).content.decode(errors="replace")
            case "search_code":
                out = _search(tree, args["pattern"])
            case "edit_file":
                out = _edit(tree, args["path"], args["old_string"], args["new_string"])
            case _:
                result = run_check()
                out = json.dumps(
                    {"exit_code": result.exit_code, "timed_out": result.timed_out, "output_tail": result.output_tail}
                )
    except (PolicyError, StaleEditError, FileNotFoundError, IsADirectoryError, UnicodeDecodeError, re.error) as exc:
        return ToolResult(f"{type(exc).__name__}: {exc}", is_error=True)
    return ToolResult(out[:MAX_RESULT_CHARS])
