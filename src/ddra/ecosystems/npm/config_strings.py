"""The quoted strings and YAML list items of a runner config or source file, read in linear time (config_refs).

strings() finds the same values, in the same order, as one regular expression would (tests/unit/npm/
test_config_strings.py keeps that expression and compares the two):

    "..." or '...'   on one line; a backslash escapes any character but a newline
    `...`            may span lines; no `$` and no backslash inside
    - item           at the start of a line, unquoted, up to a space or `#` (blank lines around the `-` are fine)

The plain expression is quadratic. A quote with no closing quote is read to the end of the line, then every escaped
quote after it is read to the same end again; a run of blank lines is read again from each of its lines. Here a
failed read tells where the same kind of read must fail too, and those starts are skipped, so no character is read
more than a fixed number of times.
"""

import re

_START = re.compile(r"""["'`]|^(?=[\s-])""", re.M)
# What may stand between two quotes. Possessive: a body never gives characters back.
_BODY = {
    '"': re.compile(r"""(?:[^"\\\n]++|\\.)*+"""),
    "'": re.compile(r"""(?:[^'\\\n]++|\\.)*+"""),
    "`": re.compile(r"""[^`$\\]*+"""),
}
_DASH = re.compile(r"\s*+(-?)\s*+")
_ITEM = re.compile(r"""[^\s#'"][^\s#]*+""")

# `key: value` for an option that names a folder or a pattern: an array, one string, or the rest of the line.
_KEY = r"""["']?\b(?:%s)\b["']?\s*:\s*"""
_LIST = r"\[[^\]]*\]|"
_VALUE = r""""[^"\n]*"|'[^'\n]*'|`[^`]*`|(?:\n[ \t]*-[^\n]*)+|[^\n,}]*"""


def strings(text: str) -> list[str]:
    """Every quoted string and YAML list item, in order."""
    out: list[str] = []
    failed = {'"': 0, "'": 0, "`": 0, "": 0}  # no read of this kind can succeed from a start before this offset
    pos = 0
    while (start := _START.search(text, pos)) is not None:
        kind, at = start.group(), start.start()
        pos = at + 1
        if at < failed[kind]:
            continue
        if kind:
            # On a failure every quote of this kind up to `end` is an escaped one, so a read from it splits the
            # line into the same characters and escapes, and stops at the same `end`.
            end = _BODY[kind].match(text, pos).end()  # type: ignore[union-attr]  # it can match nothing, so it matches
            if text.startswith(kind, end):
                out.append(text[pos:end])
                pos = end + 1
            else:
                failed[kind] = end
            continue
        dash = _DASH.match(text, at)
        assert dash is not None
        item = _ITEM.match(text, dash.end()) if dash.group(1) else None
        if item is not None:
            out.append(item.group())
            pos = item.end()
        else:
            failed[""] = dash.end()  # only blanks and at most this one dash lie before it
        # `pos` may still be inside the blanks: a quote cannot start there, and later line starts are skipped
    return out


class OptionDropper:
    """Replace `key: value` by a space for the given option names, in linear time."""

    def __init__(self, names: tuple[str, ...]) -> None:
        key = _KEY % "|".join(names)
        self._any = re.compile(f"{key}(?:{_LIST}{_VALUE})")
        self._no_list = re.compile(f"{key}(?:{_VALUE})")

    def __call__(self, text: str) -> str:
        """The same text as `_any.sub(" ", text)`. An array with no `]` after it is read to the end of the file, so
        after the last `]` arrays are not tried: they could only fail."""
        last = text.rfind("]")
        out: list[str] = []
        pos = 0
        while (found := (self._any if pos <= last else self._no_list).search(text, pos)) is not None:
            out += (text[pos : found.start()], " ")
            pos = found.end()
        out.append(text[pos:])
        return "".join(out)
