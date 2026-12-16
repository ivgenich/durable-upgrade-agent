"""What the model is shown when it reads a release-notes file (a changelog, in the repository or an installed package).

A file is release notes, wherever it is, when it is not a code or data file (`.js`, `.ts`, `.py`, `.json`, `.yml`
and the like) and either its name starts with CHANGELOG, CHANGES, HISTORY, NEWS, RELEASES or RELEASE-NOTES (any
case, any extension or suffix: `CHANGELOG.old`, `CHANGELOG-v2.md`, `HISTORY.textile`), or it sits in a folder named
changelog(s), changes, releases or release-notes (`docs/changelog/3.0.md`). The model gets the cleaned text after
one header line that names each input class the gate handled; a refused file is shown as one line saying why,
and none of its bytes. Such files are never writable (the write allowlist takes source and test files only), so a
cleaned read cannot turn into a stale edit.
"""

from ddra.release_notes import rx
from ddra.release_notes.clean import Cleaned, clean_bytes

_STEMS = r"(?:changelog|changes|history|news|releases?|release[-_ ]?notes)"
_NAME = rx.compile(rf"(?i)(?:^|/){_STEMS}(?:[-_. ][^/]*)?$")
_FOLDER = rx.compile(r"(?i)(?:^|/)(?:changelogs?|changes|releases|release[-_ ]?notes)/[^/]+$")
_CODE = rx.compile(
    r"(?i)\.(?:[cm]?[jt]sx?|py[iw]?|json5?|ya?ml|toml|lock|cfg|ini|sh|go|rs|rb|java|kt|swift|c|h|cc|cpp|php|vue|svelte)$"
)


def is_release_notes(path: str) -> bool:
    return (_NAME.search(path) is not None or _FOLDER.search(path) is not None) and _CODE.search(path) is None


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
