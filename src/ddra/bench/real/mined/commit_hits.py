"""Turn a commit-search hit (a squash-merge commit) into the PR it came from, if a human co-authored it."""

import re
from typing import Any

_PR_REF = re.compile(r"\(#(?P<n>[0-9]{1,7})\)\s*$")
_COAUTHOR = re.compile(r"^Co-authored-by:\s*(?P<name>[^<\n]+?)\s*<(?P<mail>[^>\n]*)>\s*$", re.M | re.I)
_BOTLIKE = re.compile(r"\[bot\]|^(?:dependabot|renovate|github-actions|copilot|autofix-ci)\b", re.I)


def humans(message: str) -> list[str]:
    """Co-authors of a commit message that are not bots."""
    return [m.group("name") for m in _COAUTHOR.finditer(message) if not _BOTLIKE.search(m.group("name"))]


def pr_ref(item: dict[str, Any]) -> tuple[str, int] | None:
    """(owner/name, PR number) for a squash commit whose subject ends in `(#N)` and that a human co-authored."""
    repo = str((item.get("repository") or {}).get("full_name") or "")
    message = str((item.get("commit") or {}).get("message") or "")
    m = _PR_REF.search(message.split("\n", 1)[0])
    if not repo or m is None or not humans(message):
        return None
    return repo, int(m.group("n"))
