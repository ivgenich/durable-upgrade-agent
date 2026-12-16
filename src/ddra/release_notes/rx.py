"""Every pattern in this package is compiled here, with RE2: matching time is linear in the text, so no input can
make a rule backtrack (Python's `re` took 7 s on 20,000 `*` for one earlier rule). RE2 has no lookaround; rules
that need context match it as a group and put it back. Flags are written inline: `(?i)`, `(?m)`, `(?s)`."""

from collections.abc import Callable
from typing import Any

import re2

_MEMORY = 64 << 20  # bytes RE2 may use for one compiled pattern

Pattern = Any  # re2._Regexp; google-re2 ships no type information
Match = Any  # re2._Match


def compile(pattern: str) -> Pattern:
    options = re2.Options()
    options.log_errors = False
    options.max_mem = _MEMORY
    return re2.compile(pattern, options)


def subn(pattern: Pattern, repl: str | Callable[[Match], str], text: str) -> tuple[str, int]:
    out, n = pattern.subn(repl, text)
    return str(out), int(n)
