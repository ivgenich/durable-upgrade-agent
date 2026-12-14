"""Diff limits: a patch a reviewer cannot see in full in the proposal comment must go to a human.

The proposal comment shows a capped diff (approval.diff). If the cap would cut it, a reviewer approving the hash
approves bytes they did not see. Very long lines hide code off-screen, and a huge patch is not reviewable at all.
Hidden characters (approval.hidden_chars: control, format, bidi, blank letters, odd spaces, U+2028/U+2029) are shown
escaped, but a reviewer skims past an escape, and U+2028 ends a `//` comment for Node: added ones go to a human too
(`hidden_chars_added`). So do added non-ASCII characters in JS code outside strings and comments (security.lookalikes:
Cyrillic or Greek look-alike letters, fullwidth punctuation), which an escape-free diff would show as ASCII.
Each of these is a finding, so the risk decision is `needs_human`.
"""

from collections.abc import Mapping

from ddra.approval import hidden_chars
from ddra.approval.diff import MAX_CHARS, full_diff, visible
from ddra.security import lookalikes
from ddra.security.reasons import Finding, Reason

MAX_LINE_CHARS = 1_000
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
        longest = max((len(line) for line in data.splitlines() if line not in old_lines), default=0)
        if longest > MAX_LINE_CHARS:
            detail = f"a changed line is {longest} characters (limit {MAX_LINE_CHARS}); review cannot see it"
            findings.append(Finding(Reason.LONG_LINE, path, detail))
        before, after = _hidden(base.get(path, b"")), _hidden(data)
        if after > before:
            detail = f"hidden characters {before} -> {after} (control, format, zero-width, bidi, blank or separator)"
            findings.append(Finding(Reason.HIDDEN_CHARS, path, detail))
        old_code, new_code = lookalikes.code_chars(path, base.get(path, b"")), lookalikes.code_chars(path, data)
        if len(new_code) > len(old_code):
            added = [ch for ch in new_code if ch not in old_code] or new_code
            detail = f"non-ASCII characters in code (not in a string or comment): {lookalikes.describe(added)}"
            findings.append(Finding(Reason.HIDDEN_CHARS, path, detail))
    text = visible(full_diff({p: base[p] for p in patch if base.get(p)}, dict(patch)))
    if len(text) > MAX_CHARS - DIFF_MARGIN:
        detail = f"diff is {len(text)} characters; the proposal comment shows at most {MAX_CHARS - DIFF_MARGIN}"
        findings.append(Finding(Reason.DIFF_TRUNCATED, "", detail))
    return findings


def _hidden(data: bytes) -> int:
    """Hidden characters in `data`. CRLF line ends are ordinary (visible() shows them as LF); a lone CR is not."""
    return hidden_chars.count(data.decode("utf-8", errors="replace").replace("\r\n", "\n"))
