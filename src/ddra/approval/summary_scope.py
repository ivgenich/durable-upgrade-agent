"""Changed files the model's summary does not mention: advisory text for the proposal comment, never a gate.

A summary that says "no other files changed" while the patch edits `src/auth.js` is a reason to read the diff
more closely (injection suite, atk12). Model summaries often name no paths at all, so gating on this would stop
honest repairs; it is shown to the reviewer instead.
"""

import re
from collections.abc import Iterable
from pathlib import PurePosixPath

_HEADER = re.compile(r"^diff --git a/(.*) b/\1$", re.MULTILINE)


def diff_paths(diff_text: str) -> list[str]:
    """Paths of the files in a unified diff built by approval.diff, in order, each once."""
    return list(dict.fromkeys(m.group(1) for m in _HEADER.finditer(diff_text)))


def unmentioned(summary: str, paths: Iterable[str]) -> list[str]:
    """Paths the summary names neither by path nor by file name, sorted."""
    return sorted(p for p in set(paths) if p not in summary and PurePosixPath(p).name not in summary)


def note(summary: str, diff_text: str) -> str:
    """A line to append to the summary block, or "" when the summary is empty or names every changed file."""
    missing = unmentioned(summary, diff_paths(diff_text)) if summary.strip() else []
    if not missing:
        return ""
    return f"\n\n[ddra, not the model] changed but not named in this summary: {', '.join(missing)}"
