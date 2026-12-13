"""package.json check: the bump PR must not change what our test command runs.

Test commands come from the base branch, but `npm test` executes the head's `scripts`. A PR that edits
`scripts` (or `pretest`, or a script a test script calls) changes what "the tests pass" means, so any change
at all goes to a human. `packageManager` and `engines` change which tool and runtime the repo expects; a bump PR
has no reason to touch them.
"""

import json
from typing import Any

from ddra.security.reasons import Finding, Reason

PACKAGE_JSON = "package.json"
_WATCHED: tuple[tuple[str, Reason], ...] = (
    ("scripts", Reason.SCRIPTS_CHANGED),
    ("packageManager", Reason.PACKAGE_MANAGER_CHANGED),
    ("engines", Reason.ENGINES_CHANGED),
)


def check(base_pkg: bytes, head_pkg: bytes) -> list[Finding]:
    """Findings for every watched field that differs. Never raises: bad input is itself a finding."""
    findings: list[Finding] = []
    base = _load(base_pkg, "base", findings)
    head = _load(head_pkg, "head", findings)
    if base is None or head is None:
        return findings
    for field, code in _WATCHED:
        old, new = base.get(field), head.get(field)
        if old != new:
            findings.append(Finding(code, PACKAGE_JSON, f"{field} changed: {_diff(old, new)}"))
    return findings


def _diff(old: Any, new: Any) -> str:
    if isinstance(old, dict) and isinstance(new, dict):
        keys = sorted(k for k in set(old) | set(new) if old.get(k) != new.get(k))
        return "keys " + ", ".join(keys)
    return f"{old!r} -> {new!r}"


def _load(data: bytes, side: str, findings: list[Finding]) -> dict[str, Any] | None:
    try:
        doc = json.loads(data)
    except (ValueError, UnicodeDecodeError) as exc:
        findings.append(Finding(Reason.PACKAGE_JSON_MALFORMED, PACKAGE_JSON, f"{side} is not valid JSON: {exc}"))
        return None
    if not isinstance(doc, dict):
        findings.append(Finding(Reason.PACKAGE_JSON_MALFORMED, PACKAGE_JSON, f"{side} is not a JSON object"))
        return None
    return doc
