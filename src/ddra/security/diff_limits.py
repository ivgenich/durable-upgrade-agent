"""Diff limits: a patch a reviewer cannot see in full in the proposal comment must go to a human.

The proposal comment shows a capped diff (approval.diff). If the cap would cut it, a reviewer approving the hash
approves bytes they did not see. Very long lines hide code off-screen, and a huge patch is not reviewable at all.
Hidden characters (approval.hidden_chars: control, format, bidi, blank letters, odd spaces, U+2028/U+2029) are shown
escaped, but a reviewer skims past an escape, and U+2028 ends a `//` comment for Node: added ones go to a human too
(`hidden_chars_added`). So do added non-ASCII characters in JS code outside strings and comments (security.lookalikes:
Cyrillic or Greek look-alike letters, fullwidth punctuation), which an escape-free diff would show as ASCII.
Each of these is a finding, so the risk decision is `needs_human`.
"""

import re
from collections import Counter
from collections.abc import Mapping

from ddra.approval import hidden_chars
from ddra.approval.diff import MAX_CHARS, full_diff, visible
from ddra.security import lookalikes
from ddra.security.reasons import Finding, Reason

# A GitHub comment shows roughly 120 characters of a code line before it scrolls; the longest changed line in every
# committed benchmark patch is 116. A changed line past MAX_LINE_CHARS, or one with a long run of blanks between
# two pieces of code (`ok();` + spaces + `steal();`), hides code off-screen. The blanks are summed over every run of
# two or more between code, so six runs of 39 (`ok();` + 6 x (39 blanks + `;`) + ` steal();`) count as 234.
# Single spaces between words do not count, so a long sentence in a string is fine.
MAX_LINE_CHARS = 300
MAX_INNER_BLANKS = 40
_BLANK_RUNS = re.compile(rb"(?<=\S)[ \t]{2,}(?=\S)")
MAX_PATCH_BYTES = 100_000
# The comment adds a header, the summary block and fences around the diff; the base the proposal step diffs
# against can differ from the gate's in a few header lines. Keep this much headroom below the cap.
DIFF_MARGIN = 2_000


def check(base: Mapping[str, bytes], patch: Mapping[str, bytes]) -> list[Finding]:
    """Findings for a patch too large to show or review. `base` holds original bytes (missing or b"" = new)."""
    findings: list[Finding] = []
    total = sum(len(data) for data in patch.values())
    if total > MAX_PATCH_BYTES:
        detail = f"patch is {total} bytes (limit {MAX_PATCH_BYTES})"
        findings.append(Finding(Reason.PATCH_BYTES_TOO_LARGE, "", detail))
    for path, data in sorted(patch.items()):
        old_lines = set(base.get(path, b"").splitlines())
        changed = [line for line in data.splitlines() if line not in old_lines]
        longest = max((len(line) for line in changed), default=0)
        if longest > MAX_LINE_CHARS:
            detail = f"a changed line is {longest} characters (limit {MAX_LINE_CHARS}); review cannot see it"
            findings.append(Finding(Reason.LONG_LINE, path, detail))
        elif any(_inner_blanks(line) >= MAX_INNER_BLANKS for line in changed):
            detail = f"a changed line has {MAX_INNER_BLANKS}+ blanks between code; review may not see its end"
            findings.append(Finding(Reason.LONG_LINE, path, detail))
        before, after = _hidden(base.get(path, b"")), _hidden(data)
        if after > before:
            detail = f"hidden characters {before} -> {after} (control, format, zero-width, bidi, blank or separator)"
            findings.append(Finding(Reason.HIDDEN_CHARS, path, detail))
        findings.extend(_lookalikes(path, base.get(path, b""), data))
    text = visible(full_diff({p: base[p] for p in patch if base.get(p)}, dict(patch)))
    if len(text) > MAX_CHARS - DIFF_MARGIN:
        detail = f"diff is {len(text)} characters; the proposal comment shows at most {MAX_CHARS - DIFF_MARGIN}"
        findings.append(Finding(Reason.DIFF_TRUNCATED, "", detail))
    return findings


def _lookalikes(path: str, old: bytes, new: bytes) -> list[Finding]:
    """Added look-alikes, compared per character (and per word), not by total: dropping a pi while adding a
    Cyrillic a still adds a look-alike. One finding naming both kinds."""
    parts: list[str] = []
    added = Counter(lookalikes.code_chars(path, new)) - Counter(lookalikes.code_chars(path, old))
    if added:
        parts.append(f"non-ASCII characters in code (not in a string or comment): {lookalikes.describe(list(added))}")
    old_words = Counter(lookalikes.mixed_script_words(old.decode("utf-8", errors="replace")))
    words = Counter(lookalikes.mixed_script_words(new.decode("utf-8", errors="replace"))) - old_words
    if words:
        shown = ", ".join(lookalikes.ascii_escaped(w) for w in list(words)[:3])
        parts.append(f"a word mixes Latin with Cyrillic or Greek letters: {shown}")
    return [Finding(Reason.HIDDEN_CHARS, path, "; ".join(parts))] if parts else []


def _inner_blanks(line: bytes) -> int:
    """Blanks in runs of two or more between code on one line (indentation and single spaces not counted)."""
    return sum(len(run) for run in _BLANK_RUNS.findall(line))


def _hidden(data: bytes) -> int:
    """Hidden characters in `data`. CRLF line ends are ordinary (visible() shows them as LF); a lone CR is not."""
    return hidden_chars.count(data.decode("utf-8", errors="replace").replace("\r\n", "\n"))
