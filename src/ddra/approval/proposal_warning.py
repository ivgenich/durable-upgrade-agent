"""The warnings at the top of a proposal comment, one alert per kind of finding (verification/warnings.py).

Fixed text of ours. The only repo-derived parts are the file path (from the patch or the repo, shown as inline code
with a backtick run longer than any inside it, hidden characters made visible) and line numbers.
"""

import re
from typing import Any

from ddra.core.diff import visible

MAX_PLACES = 10  # files listed; the rest are counted
MAX_LINES = 10  # line numbers per file; the rest are counted


HEADLINES = {
    "expected_value_changed": (
        "**This patch changes what an existing test expects.** The assertion still checks the same thing and now"
        " expects a different value. A fix should change the code, not the expected result: check that each new"
        " value is right before you approve. Line numbers are in the patched file."
    ),
    "untouched_importer": (
        "**Files that use the bumped package were left as they are.** The patch changed other files that use it."
        " Check that these still work with the new version before you approve."
    ),
}
FALLBACK = "**ddra's checks flagged this patch.** Read the places below before you approve."


def block(warnings: list[dict[str, Any]], room: int | None = None) -> list[str]:
    """Markdown lines (a GitHub warning alert per kind of finding, each followed by a blank line), or none when
    there is nothing to warn about. Our own text; the path and line numbers come from the patch.

    With `room`, the lines joined by newlines take at most `room` characters when they can (RA-03: long paths could
    push the proposal past GitHub's comment limit): places are listed in order while they fit, and each kind ends
    with a count of the places not shown. Every headline stays."""
    groups = _groups(warnings)
    full = _render(groups, None)
    if room is None or _size(full) <= room:
        return full
    shown = {code: 0 for code, _ in groups}
    for code, places in groups:
        for _ in places[:MAX_PLACES]:
            shown[code] += 1
            if _size(_render(groups, shown)) > room:
                shown[code] -= 1
                break
    return _render(groups, shown)


def _groups(warnings: list[dict[str, Any]]) -> list[tuple[str, list[dict[str, Any]]]]:
    codes = list(dict.fromkeys(str(w.get("code", "")) for w in warnings))
    return [(code, [w for w in warnings if str(w.get("code", "")) == code]) for code in codes]


def _render(groups: list[tuple[str, list[dict[str, Any]]]], shown: dict[str, int] | None) -> list[str]:
    """`shown` None: up to MAX_PLACES per kind, the rest counted as files. Else that many, the rest "not shown"."""
    out: list[str] = []
    for code, places in groups:
        n = MAX_PLACES if shown is None else shown[code]
        out += ["> [!WARNING]", f"> {HEADLINES.get(code, FALLBACK)}", ">"]
        out += [f"> - {_code(str(w.get('path', '')))}{_lines(w.get('lines') or [])}" for w in places[:n]]
        if len(places) > n:
            more = len(places) - n
            out.append(
                f"> - and {more} more files"
                if shown is None
                else f"> - {more} more warnings not shown (cut to fit GitHub's comment limit)"
            )
        out.append("")
    return out


def _size(lines: list[str]) -> int:
    return len("\n".join(lines))


def _lines(lines: list[int]) -> str:
    if not lines:
        return ""
    shown = ", ".join(str(int(n)) for n in lines[:MAX_LINES])
    more = f" and {len(lines) - MAX_LINES} more" if len(lines) > MAX_LINES else ""
    return f" line{'s' if len(lines) > 1 else ''} {shown}{more}"


def _code(path: str) -> str:
    text = re.sub(r"[\r\n]+", " ", visible(path))
    longest = max((len(m) for m in re.findall(r"`+", text)), default=0)
    fence = "`" * (longest + 1)
    return f"{fence} {text} {fence}" if longest else f"{fence}{text}{fence}"
