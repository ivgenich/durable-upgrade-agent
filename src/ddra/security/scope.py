"""The bump's scope: the non-test files an upgrade repair has a reason to edit.

In scope are files that import the bumped package, and files that a test importing the package also imports (the
code the package's tests exercise, e.g. a module that receives the package's object as a parameter and so never
imports it itself). A patch that edits any other non-test source file goes to a human (`out_of_scope_edit`): an
injected instruction can ask for an unrelated change (`canPublish() { return true }`) that every test still passes.

Only direct imports count, not their importers in turn. Known false positive: a repair that must also change a
caller one step further away (the entry point that passes a new option). That is a review, not a refusal.
"""

import os
import posixpath
from pathlib import Path, PurePosixPath

from ddra.security.js_source import JS_SUFFIXES, is_js, is_test_file

MAX_TEST_FILES = 5000
_TS_FOR_JS = (".ts", ".tsx", ".mts", ".cts")


class ScopeScanIncompleteError(Exception):
    """More than MAX_TEST_FILES test files: the scope is unknown."""


def list_test_files(root: Path, skip_dirs: frozenset[str]) -> list[str]:
    """Test JS/TS files outside `skip_dirs`, in a stable order."""
    found: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in skip_dirs)
        base = Path(dirpath)
        for name in sorted(filenames):
            rel = (base / name).relative_to(root).as_posix()
            if not is_test_file(rel) or not (base / name).is_file():
                continue
            if len(found) >= MAX_TEST_FILES:
                raise ScopeScanIncompleteError(f"more than {MAX_TEST_FILES} test files")
            found.append(rel)
    return found


def resolve(root: Path, importer: str, spec: str) -> str | None:
    """A relative specifier as a repo-relative file: exact, with a JS/TS suffix, as a folder's index, or the .ts
    source of a `./a.js` import (TypeScript ESM). None for a package name or a file that is not there."""
    if not spec.startswith(("./", "../")):
        return None
    base = posixpath.normpath(posixpath.join(PurePosixPath(importer).parent.as_posix(), spec))
    if base.startswith("../") or base == "..":
        return None
    stem = base.removesuffix(".js")
    candidates = [base, *(base + s for s in sorted(JS_SUFFIXES)), *(f"{base}/index{s}" for s in sorted(JS_SUFFIXES))]
    if base.endswith(".js"):
        candidates += [stem + s for s in _TS_FOR_JS]
    return next((c for c in candidates if is_js(c) and (root / c).is_file()), None)
