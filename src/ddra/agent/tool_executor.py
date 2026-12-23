"""Run one tool call against the canonical tree. Pure in-memory and deterministic, except run_tests.

Because file tools only read and edit the in-memory tree, a replayed workflow that feeds the same recorded
model turns rebuilds the exact same tree without re-running anything. run_tests goes through `run_check`,
which the workflow makes a durable step.
"""

import errno
import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ddra.agent import code_search, declare_tool
from ddra.agent.tool_schemas import TOOL_NAMES
from ddra.core import path_policy, secret_text
from ddra.core.path_policy import PolicyError
from ddra.release_notes import channel
from ddra.sandbox.canonical_tree import CanonicalTree, StaleEditError
from ddra.sandbox.checks import CheckResult

MAX_RESULT_CHARS = 40_000
RunCheck = Callable[[], CheckResult]


@dataclass(frozen=True)
class ToolResult:
    content: str
    is_error: bool = False


def _invalid(args: dict[str, Any], *keys: str) -> str | None:
    for key in keys:
        value = args.get(key)
        if not isinstance(value, str):
            return f"missing or non-string argument: {key}"
        try:
            value.encode()
        except UnicodeEncodeError:  # a lone surrogate such as "\ud800": no file or pattern can hold it
            return f"argument {key} is not valid Unicode (a lone surrogate); nothing was run"
    return None


MAX_LISTED = 500


def _list(tree: CanonicalTree, directory: str) -> str:
    """Files under `directory` (repo-relative; "", "." and "./" mean the root). Dot-directories such as .github are
    listed like any other; a path that leaves the repository is refused."""
    rel = path_policy.normalize(directory) if directory.strip() else "."
    prefix = "" if rel == "." else rel
    files = [f for f in tree.list_files() if not prefix or f == prefix or f.startswith(prefix + "/")]
    shown = "\n".join(files[:MAX_LISTED]) or "no files"
    more = len(files) - MAX_LISTED
    return shown + (f"\n({more} more files not listed; list a subdirectory)" if more > 0 else "")


def _readable(tree: CanonicalTree, path: str) -> str:
    """The path, normalised; a file that may hold secrets is refused (core/secret_paths.py)."""
    rel = path_policy.normalize(path)
    if (why := tree.read_refusal(rel)) is not None:
        raise PolicyError(why)
    return rel


def _edit(tree: CanonicalTree, path: str, old: str, new: str) -> str:
    if secret_text.MASK in old or secret_text.MASK in new:
        raise PolicyError(
            f"{secret_text.MASK} stands for a value hidden from you, not for the file's text;"
            " choose an old_string and a new_string without it"
        )
    current = tree.read(_readable(tree, path))
    text = current.content.decode()
    count = text.count(old)
    if count != 1:
        raise PolicyError(f"old_string must occur exactly once in {current.path}; found {count}")
    if secret_text.cuts(text, text.index(old), len(old)):
        raise PolicyError("old_string covers a part of a value that is hidden from you; choose one next to it")
    tree.edit(current.path, text.replace(old, new, 1).encode(), before_sha256=current.sha256)
    return f"edited {current.path}"


def refused_edit(
    name: str, args: dict[str, Any], refusal: Callable[[str], str | None] = path_policy.write_refusal
) -> str | None:
    """For an edit_file call on a path the write allowlist refuses (or an invalid path such as `../x` or `~/.npmrc`):
    that path, normalised when possible. None for every other call. Pure: decided from the path alone, before (and
    whether or not) the edit itself fails for another reason, such as the file not existing. `refusal` is the tree's
    write allowlist (CanonicalTree.write_refusal: npm or Python)."""
    path = args.get("path")
    if name != "edit_file" or not isinstance(path, str):
        return None
    try:
        rel = path_policy.normalize(path)
    except PolicyError:
        return path
    return rel if refusal(rel) is not None else None


def _read(tree: CanonicalTree, path: str) -> str:
    """A file's text, secrets masked. Release notes (a changelog, anywhere) are cleaned by the release-notes gate."""
    found = tree.read(_readable(tree, path))
    if channel.is_release_notes(found.path):
        return channel.present(found.content)
    return found.content.decode(errors="replace")


# What a wrong path from the model gives: a file used as a folder, a component over the file system's limit. Any other
# error (EIO, ENOSPC, EACCES, EMFILE) is the host's trouble: it ends the run instead of reading as the model's mistake.
_PATH_ERRNOS = frozenset({errno.ENOTDIR, errno.ENAMETOOLONG})


def _file_error(exc: OSError, name: str, args: dict[str, Any]) -> str | None:
    """The tool error for a path that cannot be opened, or None when it is not the path's fault. It names the path
    as the model gave it (repo-relative): the exception's own text can hold the host's path."""
    opens = name in ("read_file", "edit_file")  # only these open the path the model names
    if not isinstance(exc, FileNotFoundError | IsADirectoryError) and not (opens and exc.errno in _PATH_ERRNOS):
        return None
    where = path_policy.normalize(args["path"]) if opens else "a file"
    return f"{type(exc).__name__}: {exc.strerror or 'not in the repository'}: {where}"


def execute(name: str, args: dict[str, Any], tree: CanonicalTree, run_check: RunCheck) -> ToolResult:
    if name not in TOOL_NAMES:
        return ToolResult(f"unknown tool {name}", is_error=True)
    if name == declare_tool.NAME:  # needs the round's declarations: tool_batch runs it
        return ToolResult(f"{name} is run by the round, not here", is_error=True)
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
                out = _read(tree, args["path"])
            case "search_code":
                out = code_search.search(tree, args["pattern"])
            case "edit_file":
                out = _edit(tree, args["path"], args["old_string"], args["new_string"])
            case _:
                result = run_check()
                tail = tree.masked(result.output_tail)  # before json.dumps escapes its lines
                out = json.dumps({"exit_code": result.exit_code, "timed_out": result.timed_out, "output_tail": tail})
    except (PolicyError, StaleEditError, UnicodeDecodeError) as exc:
        return ToolResult(f"{type(exc).__name__}: {exc}", is_error=True)
    except OSError as exc:
        if (said := _file_error(exc, name, args)) is None:
            raise
        return ToolResult(said, is_error=True)
    out = tree.masked(out)  # before the cut, which could leave half a key
    if len(out) > MAX_RESULT_CHARS:
        cut = len(out) - MAX_RESULT_CHARS
        out = out[:MAX_RESULT_CHARS] + f"\n(result cut: {cut} more characters not shown)"
    return ToolResult(out)
