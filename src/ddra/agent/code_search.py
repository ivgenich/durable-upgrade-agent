"""The `search_code` tool: a regex search over the canonical tree that cannot hang the process.

Patterns run on RE2 (`google-re2`), whose matching time is linear in the text. Python's `re` backtracks: even
`.*.*.*z` on one 2,000-character line ran for minutes while holding the GIL, which stopped every other thread of
the service, and the same tool call ran again after a restart. RE2 refuses the features that need backtracking
(backreferences, lookaround); such a pattern is a tool error the model can correct, never a slow search.
"""

import itertools
import time

import re2

from ddra.core.path_policy import PolicyError
from ddra.release_notes import channel, clean
from ddra.sandbox.canonical_tree import CanonicalTree

MAX_PATTERN_LEN = 200
MAX_SEARCH_HITS = 50
MAX_LINE_SEARCH = 2_000  # characters of each line the regex sees
MAX_HIT_CHARS = 200  # characters of each matching line shown
SEARCH_BUDGET_S = 2.0
_RE2_MEMORY = 8 << 20  # bytes RE2 may use for one compiled pattern


def compile_pattern(pattern: str) -> re2._Regexp:
    """The compiled pattern, or PolicyError naming why RE2 refuses it."""
    if len(pattern) > MAX_PATTERN_LEN:
        raise PolicyError(f"pattern longer than {MAX_PATTERN_LEN} characters")
    options = re2.Options()
    options.log_errors = False
    options.max_mem = _RE2_MEMORY
    try:
        return re2.compile(pattern, options)
    except re2.error as exc:
        detail = exc.args[0].decode(errors="replace") if exc.args and isinstance(exc.args[0], bytes) else str(exc)
        raise PolicyError(
            f"pattern not supported ({detail}); search_code uses RE2 syntax: no backreferences or lookaround"
        ) from exc


def _text(data: bytes, rel: str) -> str:
    """Release notes are searched as the gate cleaned them (a refused file as empty), the way read_file shows them."""
    if channel.is_release_notes(rel):
        return clean.clean_bytes(data).text or ""
    return data.decode(errors="replace")


def search(tree: CanonicalTree, pattern: str) -> str:
    regex = compile_pattern(pattern)
    deadline = time.monotonic() + SEARCH_BUDGET_S
    hits: list[str] = []
    skipped = 0
    held_back = 0
    for rel in itertools.chain(tree.list_files(), tree.deps_files()):  # deps: Python's site-packages only
        if tree.read_refusal(rel) is not None:
            held_back += 1
            continue
        try:
            found = tree.read(rel)
        except PolicyError, FileNotFoundError, IsADirectoryError, NotADirectoryError, PermissionError:
            # A name the path policy refuses (a backslash, a tab, a zero-width character), a link or an unreadable file
            # among the installed files, or a repo path that is something else there: read_file cannot open it either.
            # One such file must not end every search.
            skipped += 1
            continue
        # Masked before the search, not after: a pattern must not find out what the mask hides.
        text = tree.masked(_text(found.content, rel))
        for n, line in enumerate(text.splitlines(), 1):
            if time.monotonic() > deadline:
                return "\n".join([*hits, f"(search stopped after {SEARCH_BUDGET_S}s; results incomplete)"])
            if regex.search(line[:MAX_LINE_SEARCH]) is not None:
                hits.append(f"{rel}:{n}: {line.strip()[:MAX_HIT_CHARS]}")
                if len(hits) >= MAX_SEARCH_HITS:
                    return "\n".join(hits)
    note = [f"({skipped} files not searched: their paths cannot be read)"] if skipped else []
    if held_back:
        note.append(f"({held_back} files not searched: they may hold secrets)")
    return "\n".join([*(hits or ["no matches"]), *note])
