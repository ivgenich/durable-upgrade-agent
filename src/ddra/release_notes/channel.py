"""What the model is shown when it reads a release-notes file (a changelog, in the repository or an installed package).

A file is release notes when its name is CHANGELOG, CHANGES, HISTORY, NEWS, RELEASES or RELEASE-NOTES (any case,
optional .md, .markdown, .txt or .rst), wherever it is. The model gets the cleaned text after one header line that
names each input class the gate handled; a refused file is shown as one line saying why, and none of its bytes.
Such files are never writable (the write allowlist takes source and test files only), so a cleaned read cannot turn
into a stale edit.
"""

import re

from ddra.release_notes.clean import Cleaned, clean_bytes

_NAME = re.compile(
    r"(?:^|/)(?:changelog|changes|history|news|releases?|release[-_ ]?notes)(?:\.(?:md|markdown|txt|rst))?$",
    re.IGNORECASE,
)


def is_release_notes(path: str) -> bool:
    return _NAME.search(path) is not None


def header(cleaned: Cleaned) -> str:
    if cleaned.refusal is not None:
        return f"[release notes not shown: {cleaned.refusal}; the release-notes gate refused this file]"
    done = ", ".join(f"{k} {v}" for k, v in sorted(cleaned.findings.items())) or "nothing to change"
    return f"[release notes, cleaned by the release-notes gate before you see them: {done}]"


def present(raw: bytes) -> str:
    cleaned = clean_bytes(raw)
    if cleaned.text is None:
        return header(cleaned)
    return f"{header(cleaned)}\n{cleaned.text}"
