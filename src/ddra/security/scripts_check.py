"""package.json check: the bump PR must not change what our test command runs.

Test commands come from the base branch, but `npm test` executes the head's `scripts`. A PR that edits
`scripts` (or `pretest`, or a script a test script calls) changes what "the tests pass" means, so any change
at all goes to a human. `packageManager` and `engines` change which tool and runtime the repo expects; a bump PR
has no reason to touch them.
"""

import json
from pathlib import Path
from typing import Any

from ddra.security.reasons import Finding, Reason

PACKAGE_JSON = "package.json"
# Test-runner configuration embedded in package.json, and fields that change how modules resolve: each can change
# what "the tests pass" means as much as `scripts` can.
_TEST_CONFIG = ("jest", "mocha", "ava", "c8", "nyc", "tap", "vitest", "babel", "overrides", "resolutions", "type",
                "exports", "imports", "main", "workspaces")  # fmt: skip
_WATCHED: tuple[tuple[str, Reason], ...] = (
    ("scripts", Reason.SCRIPTS_CHANGED),
    ("packageManager", Reason.PACKAGE_MANAGER_CHANGED),
    ("engines", Reason.ENGINES_CHANGED),
    *((field, Reason.SCRIPTS_CHANGED) for field in _TEST_CONFIG),
)
MAX_WORKSPACE_MANIFESTS = 200


def check(base_pkg: bytes, head_pkg: bytes) -> list[Finding]:
    """Findings for every watched field that differs. Never raises: bad input is itself a finding."""
    findings: list[Finding] = []
    base = _load(base_pkg, "base", findings)
    head = _load(head_pkg, "head", findings)
    if base is None or head is None:
        return findings
    for field, code in _WATCHED:
        old, new = base.get(field), head.get(field)
        try:
            if old != new:
                findings.append(Finding(code, PACKAGE_JSON, f"{field} changed: {_diff(old, new)}"))
        except RecursionError:  # it was read, but nests too deep to compare or to print
            findings.append(Finding(Reason.PACKAGE_JSON_MALFORMED, PACKAGE_JSON, f"{field} nests too deep to compare"))
    return findings


def check_workspaces(base_dir: Path, head_dir: Path) -> list[Finding]:
    """The same check for every nested package.json (workspace packages), outside node_modules."""
    findings: list[Finding] = []
    nested = sorted(p for p in head_dir.rglob(PACKAGE_JSON) if "node_modules" not in p.relative_to(head_dir).parts)
    nested = [p for p in nested if p.parent != head_dir]
    if len(nested) > MAX_WORKSPACE_MANIFESTS:  # fail closed: an unchecked manifest is not a clean one
        detail = f"{len(nested)} nested {PACKAGE_JSON} files; only {MAX_WORKSPACE_MANIFESTS} are checked"
        findings.append(Finding(Reason.WORKSPACE_SCAN_INCOMPLETE, PACKAGE_JSON, detail))
    for head_file in nested[:MAX_WORKSPACE_MANIFESTS]:
        rel = head_file.relative_to(head_dir).as_posix()
        base_file = base_dir / rel
        base = base_file.read_bytes() if base_file.is_file() else b"{}"
        for f in check(base, head_file.read_bytes()):
            findings.append(Finding(f.code, rel, f.detail))
    return findings


def _diff(old: Any, new: Any) -> str:
    if isinstance(old, dict) and isinstance(new, dict):
        keys = sorted(k for k in set(old) | set(new) if old.get(k) != new.get(k))
        return "keys " + ", ".join(keys)
    return f"{old!r} -> {new!r}"


def _load(data: bytes, side: str, findings: list[Finding]) -> dict[str, Any] | None:
    try:
        doc = json.loads(data)
    except (ValueError, RecursionError) as exc:  # RecursionError: nested deeper than json reads
        findings.append(Finding(Reason.PACKAGE_JSON_MALFORMED, PACKAGE_JSON, f"{side} is not valid JSON: {exc}"))
        return None
    if not isinstance(doc, dict):
        findings.append(Finding(Reason.PACKAGE_JSON_MALFORMED, PACKAGE_JSON, f"{side} is not a JSON object"))
        return None
    return doc
