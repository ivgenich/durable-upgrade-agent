"""Partial-migration check: the patch fixed some files that use the bumped package but not others.

If the patch edits at least one non-test file importing a bumped package, every other non-test importer must be
edited too, or a human looks. Visible tests often cover only one call site, so a fix of only that one passes them
(the first paid synthetic run did exactly this). Added after that run: its effect on the same 7 cases is not an
independent measurement. Known false positive: an importer that uses only an unchanged part of the API.
"""

import os
import re
from pathlib import Path

from ddra.security.js_source import is_js, is_test_file
from ddra.security.reasons import Finding, Reason

_SPECIFIER = re.compile(r"""(?:require\(\s*|import\(\s*|\bfrom\s+|^\s*import\s+)(['"])([^'"\n]+)\1""", re.MULTILINE)
_SKIP_DIRS = {"node_modules", ".git", "vendor", "dist", "build", "coverage"}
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


def check(root: Path, patched_paths: set[str], packages: list[str]) -> list[Finding]:
    findings: list[Finding] = []
    for package in packages:
        try:
            users = importers(root, package)
        except ScanIncompleteError as exc:
            findings.append(Finding(Reason.IMPORTER_SCAN_INCOMPLETE, "", f"{package}: {exc}; importers not checked"))
            continue
        if users & patched_paths:
            findings.extend(
                Finding(Reason.UNTOUCHED_IMPORTER, path, f"imports {package}; the patch edits other importers only")
                for path in sorted(users - patched_paths)
            )
    return findings
