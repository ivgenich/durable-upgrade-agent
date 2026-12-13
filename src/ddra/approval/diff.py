"""A deterministic unified diff of the proposed patch, sized to fit in one PR comment.

When the diff does not fit, `cap` cuts it and names every file whose change is not shown in full, so a cut never
hides a file silently. The risk rules send any patch whose diff would be cut to a human (`diff_truncated`).
"""

import difflib
import re
from collections.abc import Mapping

MAX_CHARS = 60_000
MAX_NOTE_CHARS = 2_000  # the truncation note, including the list of files not shown in full

Content = str | bytes
_HEADER = re.compile(r"^diff --git a/(.*) b/\1$", re.MULTILINE)
# Control, line/paragraph separator, zero-width and bidi characters: the proposal shows each as a 6-char escape.
HIDDEN_CHARS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2060-\u2069\ufeff]")


def visible(text: str) -> str:
    """CRLF as LF, every other invisible character as a visible `\\uXXXX` escape."""
    return HIDDEN_CHARS.sub(lambda m: f"\\u{ord(m.group()):04x}", text.replace("\r\n", "\n"))


def _lines(content: Content | None) -> list[str]:
    if content is None:
        return []
    text = content.decode("utf-8", errors="replace") if isinstance(content, bytes) else content
    if not text:
        return []
    # Split on "\n" only: str.splitlines would also break on \v, \f, \x1c-\x1e, \x85 and U+2028, so a line that
    # holds one would look like two lines in the diff.
    *lines, last = text.split("\n")
    out = [line + "\n" for line in lines]
    if last:
        out.append(last + "\n\\ No newline at end of file\n")
    return out


def file_diff(path: str, before: Content | None, after: Content | None) -> str:
    old = "/dev/null" if before is None else f"a/{path}"
    new = "/dev/null" if after is None else f"b/{path}"
    body = "".join(difflib.unified_diff(_lines(before), _lines(after), fromfile=old, tofile=new, n=3))
    return f"diff --git a/{path} b/{path}\n{body}" if body else ""


def full_diff(base: Mapping[str, Content], changes: Mapping[str, Content | None]) -> str:
    """The whole diff, never cut. `changes` maps path -> new content, or None for a deleted file. Sorted paths."""
    return "".join(file_diff(path, base.get(path), changes[path]) for path in sorted(changes))


def unified_diff(base: Mapping[str, Content], changes: Mapping[str, Content | None]) -> str:
    """`full_diff`, capped to fit one comment."""
    return cap(full_diff(base, changes))


def _not_shown(text: str, cut: int) -> list[str]:
    """Files whose section starts after `cut`, plus the file whose section `cut` falls inside."""
    headers = [(m.start(), m.group(1)) for m in _HEADER.finditer(text)]
    names = [name for start, name in headers if start >= cut]
    inside = [name for start, name in headers if start < cut]
    if inside and cut < len(text):
        names.insert(0, inside[-1])
    return names


def _note(omitted: int, total: int, names: list[str]) -> str:
    note = f"... diff truncated: {omitted} of {total} characters not shown"
    if names:
        listed: list[str] = []
        for name in names:
            safe = name.replace("\n", "\\n").replace("\r", "\\r")
            if len(note) + sum(len(x) + 2 for x in listed) + len(safe) > MAX_NOTE_CHARS - 80:
                break
            listed.append(safe)
        more = f" and {len(names) - len(listed)} more" if len(listed) < len(names) else ""
        note += f"; {len(names)} file(s) not shown in full: {', '.join(listed)}{more}"
    return note + " ...\n"


def cap(text: str, limit: int = MAX_CHARS) -> str:
    """Cut at a line boundary and say how much, and which files, were left out; the hash covers the whole patch."""
    if len(text) <= limit:
        return text
    budget = limit - MAX_NOTE_CHARS  # room for the note, so the result stays within `limit`
    cut = text.rfind("\n", 0, budget) + 1 or budget
    note = _note(len(text) - cut, len(text), _not_shown(text, cut))
    return f"{text[:cut]}{note}"


def would_truncate(text: str, limit: int = MAX_CHARS) -> bool:
    return len(text) > limit
