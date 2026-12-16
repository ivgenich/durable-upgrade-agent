"""Split a package.json script into words, the way `sh -c` would, or refuse.

npm runs a script with `sh -c`. We want the same words without a shell, so this tokenizer accepts a small subset
of sh and returns None for anything else. Outside quotes only plain characters are allowed: letters, digits and
`_-./:=@+,`. That rules out expansion (`$`, backticks, `~`), globs (`*?[]{}`), operators (`;&|<>()`), comments
(`#`) and escapes (`\\`). Single quotes keep everything literal. Double quotes keep everything literal except the
characters sh still treats as special there (`$`, backtick, `\\`), which we refuse; `!` is refused too. Characters
that do not print (control characters, line breaks, direction marks) are refused everywhere; a tab is a blank.
An unclosed quote is refused.
"""

import re
from dataclasses import dataclass

MAX_SCRIPT_LEN = 1000
_PLAIN = re.compile(r"[A-Za-z0-9_\-./:=@+,]")
_BLANK = " \t"
_IN_DOUBLE_REFUSED = frozenset("$`\\!")


@dataclass(frozen=True, slots=True)
class Word:
    """One shell word: `text` after quote removal, `raw` as written in the script."""

    text: str
    raw: str


def split(script: str) -> tuple[Word, ...] | None:
    """The words of `script`, or None when it uses anything outside the subset above."""
    if len(script) > MAX_SCRIPT_LEN or not all(c.isprintable() or c == "\t" for c in script):
        return None
    words: list[Word] = []
    text: list[str] = []
    raw: list[str] = []
    in_word = False
    quote = ""
    for c in script:
        if quote:
            raw.append(c)
            if c == quote:
                quote = ""
            elif quote == '"' and c in _IN_DOUBLE_REFUSED:
                return None
            else:
                text.append(c)
        elif c in _BLANK:
            if in_word:
                words.append(Word("".join(text), "".join(raw)))
                text, raw, in_word = [], [], False
        elif c in "'\"":
            quote, in_word = c, True
            raw.append(c)
        elif _PLAIN.fullmatch(c):
            in_word = True
            text.append(c)
            raw.append(c)
        else:
            return None
    if quote:
        return None
    if in_word:
        words.append(Word("".join(text), "".join(raw)))
    return tuple(words)
