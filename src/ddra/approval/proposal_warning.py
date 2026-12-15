"""The warning at the top of a proposal comment: an existing test now expects a different value.

Fixed text of ours. The only repo-derived parts are the file path (from the patch, shown as inline code with a
backtick run longer than any inside it, hidden characters made visible) and line numbers.
"""

import re
from typing import Any

from ddra.core.diff import visible

MAX_PLACES = 10  # files listed; the rest are counted
MAX_LINES = 10  # line numbers per file; the rest are counted


def block(warnings: list[dict[str, Any]]) -> list[str]:
    """Markdown lines (a GitHub warning alert and a blank line), or none when there is nothing to warn about."""
    if not warnings:
        return []
    out = [
        "> [!WARNING]",
        "> **This patch changes what an existing test expects.** The assertion still checks the same thing and now"
        " expects a different value. A fix should change the code, not the expected result: check that each new value"
        " is right before you approve. Line numbers are in the patched file.",
        ">",
    ]
    for w in warnings[:MAX_PLACES]:
        out.append(f"> - {_code(str(w.get('path', '')))} {_lines(w.get('lines') or [])}")
    if len(warnings) > MAX_PLACES:
        out.append(f"> - and {len(warnings) - MAX_PLACES} more files")
    return [*out, ""]


def _lines(lines: list[int]) -> str:
    shown = ", ".join(str(int(n)) for n in lines[:MAX_LINES])
    more = f" and {len(lines) - MAX_LINES} more" if len(lines) > MAX_LINES else ""
    if not lines:
        return "(line not known)"
    return f"line{'s' if len(lines) > 1 else ''} {shown}{more}"


def _code(path: str) -> str:
    text = re.sub(r"[\r\n]+", " ", visible(path))
    longest = max((len(m) for m in re.findall(r"`+", text)), default=0)
    fence = "`" * (longest + 1)
    return f"{fence} {text} {fence}" if longest else f"{fence}{text}{fence}"
