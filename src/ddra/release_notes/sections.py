"""The lines of cleaned release notes that belong to the bumped range: versions v with old < v <= new.

A version heading is a markdown heading, a setext underline's text, or a line that starts with a version
(`## 3.0.0`, `v3.0.0`, `[3.0.0] - 2026-01-01`). A line is `breaking` when it, or the sub-heading it sits under,
says "breaking" (any case). Pre-release tags are ignored when ordering (3.0.0-rc.1 counts as 3.0.0).
"""

import re
from dataclasses import dataclass

_VERSION = re.compile(r"(?<![\w.])v?(\d{1,9})\.(\d{1,9})\.(\d{1,9})(?:-[0-9A-Za-z.-]+)?(?![\w.])")
_HEADING = re.compile(r"^\s{0,3}(?:#{1,6}\s|\[?v?\d+\.\d+\.\d+)")
_BREAKING = re.compile(r"breaking", re.IGNORECASE)

Version = tuple[int, int, int]


@dataclass(frozen=True)
class Line:
    number: int  # 1-based, in the cleaned text
    version: str  # the heading's version, as written without a leading v
    text: str
    breaking: bool


def version_of(text: str) -> Version | None:
    m = _VERSION.search(text)
    return (int(m[1]), int(m[2]), int(m[3])) if m else None


def in_range(text: str, old: str, new: str) -> list[Line]:
    lo, hi = version_of(old), version_of(new)
    if lo is None or hi is None:
        return []
    out: list[Line] = []
    current: str | None = None
    under_breaking = False
    for number, line in enumerate(text.split("\n"), 1):
        m = _VERSION.search(line) if _HEADING.match(line) else None
        if m is not None:
            v = (int(m[1]), int(m[2]), int(m[3]))
            current = m.group().lstrip("v") if lo < v <= hi else None
            under_breaking = False
            continue
        if current is None:
            continue
        stripped = line.strip()
        if stripped.startswith("#") or (stripped.startswith("**") and stripped.endswith("**")):
            under_breaking = bool(_BREAKING.search(line))
        out.append(Line(number, current, line, under_breaking or bool(_BREAKING.search(line))))
    return out
