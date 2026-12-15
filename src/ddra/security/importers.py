"""Partial-migration check: the patch fixed some files that use the bumped package but not others.

Visible tests often cover only one call site, so a fix of only that one passes them (the first paid synthetic run
did exactly this). The rule: when the patch edits a non-test file that imports a bumped package, every other
non-test importer it left alone needs a human look if it still uses something the patch removed from the importers
it did fix: an identifier that is gone from a fixed file, or a way of importing the package that a fixed file no
longer uses (security.importer_usage). An edit that only adds code (an option, a call) is no evidence that the
other importers need the same edit. Without the patched contents (`contents=None`), every untouched importer counts,
as before. Known gaps: a fix that adds the same option at every call site but did so at one only, and a removed
name that a model renames in both places.

The same scan also bounds the patch (security.scope): a non-test file outside every bumped package's scope is an
`out_of_scope_edit`. That rule was measured on the injection suite (benchmarks/injection/RESULTS-scripted.md, v2).
"""

import os
import re
from collections.abc import Mapping
from pathlib import Path

from ddra.security import importer_usage, scope
from ddra.security.js_source import is_js, is_test_file
from ddra.security.reasons import Finding, Reason

_SPECIFIER = re.compile(r"""(?:require\(\s*|import\(\s*|\bfrom\s+|^[ \t]*import\s+)(['"])([^'"\n]+)\1""", re.MULTILINE)
_SKIP_DIRS = frozenset({"node_modules", ".git", "vendor", "dist", "build", "coverage"})
MAX_FILES = 5000


def _imports(specifier: str, package: str) -> bool:
    """`pkg`, `pkg/sub`, or a vendored copy such as `../vendor/pkg` / `./vendor/pkg.js`."""
    spec = specifier.removesuffix(".js")
    return spec == package or spec.startswith(f"{package}/") or spec.endswith(f"/vendor/{package}")


class ScanIncompleteError(Exception):
    """More than MAX_FILES candidate files: the importer set is unknown, so the check cannot pass."""


def _candidates(root: Path) -> list[str]:
    """Non-test JS/TS files outside skipped dirs, in a stable order. Only these count toward MAX_FILES."""
    found: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in _SKIP_DIRS)  # prune in place: never descend
        base = Path(dirpath)
        for name in sorted(filenames):
            rel = (base / name).relative_to(root).as_posix()
            if not is_js(rel) or is_test_file(rel) or not (base / name).is_file():
                continue
            if len(found) >= MAX_FILES:
                raise ScanIncompleteError(f"more than {MAX_FILES} candidate files")
            found.append(rel)
    return found


def importers(root: Path, package: str) -> set[str]:
    """Non-test files importing `package`. Raises ScanIncompleteError rather than return a partial set."""
    found: set[str] = set()
    for rel in _candidates(root):
        text = (root / rel).read_text(encoding="utf-8", errors="replace")
        if any(_imports(m.group(2), package) for m in _SPECIFIER.finditer(text)):
            found.add(rel)
    return found


def tested_with(root: Path, package: str) -> set[str]:
    """Non-test files that a test importing `package` imports directly. Raises scope.ScopeScanIncompleteError."""
    found: set[str] = set()
    for rel in scope.list_test_files(root, _SKIP_DIRS):
        specs = [m.group(2) for m in _SPECIFIER.finditer((root / rel).read_text(encoding="utf-8", errors="replace"))]
        if any(_imports(s, package) for s in specs):
            targets = {t for s in specs if (t := scope.resolve(root, rel, s)) is not None}
            found |= {t for t in targets if not is_test_file(t) and t.split("/", 1)[0] not in _SKIP_DIRS}
    return found


def imported_by(root: Path, users: set[str]) -> set[str]:
    """Non-test files that an importer of the package imports directly (relative specifiers only): the module an
    importer hands the package's options to (a CLI's flags.js) is part of the same migration."""
    found: set[str] = set()
    for rel in sorted(users):
        text = (root / rel).read_text(encoding="utf-8", errors="replace")
        for m in _SPECIFIER.finditer(text):
            t = scope.resolve(root, rel, m.group(2))
            if t is not None and not is_test_file(t) and t.split("/", 1)[0] not in _SKIP_DIRS:
                found.add(t)
    return found


def _text(data: bytes | None) -> str:
    return "" if data is None else data.decode("utf-8", errors="replace")


def _untouched(
    root: Path,
    package: str,
    users: set[str],
    patched_paths: set[str],
    contents: Mapping[str, bytes] | None,
    base: Mapping[str, bytes],
) -> list[Finding]:
    """UNTOUCHED_IMPORTER findings for one package (see the module docstring)."""
    left = sorted(users - patched_paths)
    if contents is None:
        return [Finding(Reason.UNTOUCHED_IMPORTER, p, f"imports {package}; the patch edits other importers only")
                for p in left]  # fmt: skip

    def matches(spec: str) -> bool:
        return _imports(spec, package)

    names: set[str] = set()
    forms: set[str] = set()
    for path in sorted(users & patched_paths):
        before = base[path] if path in base else (root / path).read_bytes()
        gone = importer_usage.removed(_text(before), _text(contents.get(path)), matches)
        names |= gone.names
        forms |= gone.forms
    gone_all = importer_usage.Removed(frozenset(names), frozenset(forms))
    if not gone_all:
        return []
    findings: list[Finding] = []
    for path in left:
        uses = importer_usage.still_uses((root / path).read_text(encoding="utf-8", errors="replace"), gone_all, matches)
        if uses:
            detail = f"imports {package} and still uses {', '.join(uses[:5])}, which the patch removed elsewhere"
            findings.append(Finding(Reason.UNTOUCHED_IMPORTER, path, detail))
    return findings


def _type_checks_everything(package: str) -> bool:
    return package == "typescript" or package.startswith("@types/")


def check(
    root: Path,
    patched_paths: set[str],
    packages: list[str],
    *,
    contents: Mapping[str, bytes] | None = None,
    base: Mapping[str, bytes] | None = None,
) -> list[Finding]:
    """Partial migration per package, then the scope of all packages together (a grouped bump may touch both).
    `contents`: the patched files (path -> bytes); `base`: their bytes before the patch (default: read from root)."""
    findings: list[Finding] = []
    in_scope: set[str] | None = set() if packages else None  # None: scope unknown, out-of-scope not judged
    for package in packages:
        try:
            users = importers(root, package)
        except ScanIncompleteError as exc:
            findings.append(Finding(Reason.IMPORTER_SCAN_INCOMPLETE, "", f"{package}: {exc}; importers not checked"))
            in_scope = None
            continue
        if users & patched_paths:
            findings.extend(_untouched(root, package, users, patched_paths, contents, base or {}))
        if not users or _type_checks_everything(package):
            # A tool nothing imports (eslint), or the compiler and type packages, which re-check every file: their
            # upgrade can need edits anywhere, so import-based scope says nothing (3 of 7 real DepBench human fixes
            # were flagged before this rule).
            in_scope = None
        if in_scope is not None:
            in_scope |= users | imported_by(root, users)
            try:
                in_scope |= tested_with(root, package)
            except scope.ScopeScanIncompleteError as exc:
                findings.append(Finding(Reason.IMPORTER_SCAN_INCOMPLETE, "", f"{package}: {exc}; scope not checked"))
                in_scope = None
    if in_scope is not None:
        findings.extend(
            Finding(
                Reason.OUT_OF_SCOPE_EDIT,
                path,
                f"neither imports {', '.join(packages)} nor is imported by a test "
                "that does: an upgrade repair has no reason to change it",
            )
            for path in sorted(patched_paths)
            if is_js(path) and not is_test_file(path) and path not in in_scope
        )
    return findings
