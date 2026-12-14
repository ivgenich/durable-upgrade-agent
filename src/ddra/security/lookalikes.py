"""Non-ASCII characters in JavaScript code, outside strings and comments.

A Cyrillic a (U+0430) in `password`, a Greek o (U+03BF) in `config` or a fullwidth semicolon (U+FF1B) look like
their ASCII twins in a diff, so an approver reads a different program than the one that runs. Ordinary repository
code keeps non-ASCII text in strings and comments; code itself is ASCII. A patch that adds non-ASCII code characters
goes to a human with the characters named (`hidden_chars_added`). Hidden characters are counted by diff_limits
already and skipped here. This is a text heuristic like the other gates, not a parser.
"""

import unicodedata

from ddra.approval.hidden_chars import escape, is_hidden
from ddra.security.js_source import code_only, decode, is_js


def code_chars(path: str, data: bytes) -> list[str]:
    """The non-ASCII characters of `data` outside strings and comments, in order; [] for a non-JS file."""
    if not is_js(path):
        return []
    return [ch for ch in code_only(decode(data)) if not ch.isascii() and not is_hidden(ch)]


def describe(chars: list[str], limit: int = 3) -> str:
    names = [f"{escape(ch)} {unicodedata.name(ch, 'UNNAMED')}" for ch in dict.fromkeys(chars)]
    more = f" and {len(names) - limit} more" if len(names) > limit else ""
    return ", ".join(names[:limit]) + more
