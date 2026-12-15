"""Release-notes match: does a patch touch the API names that the bumped package's own changelog names for the
bumped range? Only text already on disk is read: the changelog file inside the package as installed in the case's
node_modules (copied out of the install snapshot by `coverage_run`, kept under .cache only). No network.

Names are identifiers inside `code spans` of the changelog entries for versions old < v <= new. Two sets:
  breaking  entries under a heading that says "breaking", or lines that themselves say "breaking"
  all       every code-span identifier in the range
A patch "touches" a name when the identifier appears on a line the patch adds or removes (any file it edits).
Results keep names and counts only, never changelog or source text.
"""

import difflib
import re
from dataclasses import dataclass
from pathlib import Path

_CHANGELOG = re.compile(
    r"^(changelog|changes|history|news|releases?|release[-_]notes)(\.(md|markdown|txt|rst))?$", re.I
)
_VERSION = re.compile(r"(?<![\w.])v?(\d+)\.(\d+)\.(\d+)(?:-[0-9A-Za-z.-]+)?(?![\w.])")
_HEADING = re.compile(r"^\s*(#{1,6}\s|=+\s*$|-+\s*$|\[?v?\d+\.\d+\.\d+)")
_CODE = re.compile(r"`([^`\n]{1,80})`")
_IDENT = re.compile(r"[A-Za-z_$][\w$]*")
_BREAKING = re.compile(r"breaking", re.I)
_STOP = frozenset(
    (
        "true",
        "false",
        "null",
        "undefined",
        "new",
        "var",
        "let",
        "const",
        "function",
        "return",
        "import",
        "export",
        "default",
        "from",
        "require",
        "this",
        "class",
        "async",
        "await",
        "type",
        "interface",
        "string",
        "number",
        "boolean",
        "object",
        "any",
        "void",
        "npm",
        "yarn",
        "node",
        "the",
        "and",
    )
)
MAX_NOTES_BYTES = 2_000_000


def extract_from_snapshot(snapshot: Path, package: str, dest: Path) -> bool:
    """Copy the package's changelog out of a node_modules snapshot to `dest`; False if it ships none."""
    pkg = snapshot / "node_modules" / package
    if not pkg.is_dir() or pkg.is_symlink():
        return False
    for f in sorted(pkg.iterdir()):
        if _CHANGELOG.match(f.name) and f.is_file() and not f.is_symlink() and f.stat().st_size <= MAX_NOTES_BYTES:
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(f.read_bytes())
            return True
    return False


def _ver(text: str) -> tuple[int, int, int] | None:
    m = _VERSION.search(text)
    return (int(m[1]), int(m[2]), int(m[3])) if m else None


def parse_version(v: str) -> tuple[int, int, int]:
    got = _ver(v)
    if got is None:
        raise ValueError(f"not a version: {v!r}")
    return got


@dataclass(frozen=True)
class Notes:
    found: bool
    sections: int  # changelog entries in the bumped range
    breaking: frozenset[str]
    all: frozenset[str]


def _idents(line: str) -> set[str]:
    out: set[str] = set()
    for span in _CODE.findall(line):
        out |= {w for w in _IDENT.findall(span) if len(w) >= 3 and w.lower() not in _STOP}
    return out


def names_in_range(text: str, old: str, new: str) -> Notes:
    """The code-span identifiers of changelog entries for versions old < v <= new."""
    lo, hi = parse_version(old), parse_version(new)
    in_range, sections, under_breaking = False, 0, False
    breaking: set[str] = set()
    every: set[str] = set()
    for line in text.splitlines():
        v = _ver(line) if _HEADING.match(line) else None
        if v is not None:
            in_range = lo < v <= hi
            sections += in_range
            under_breaking = False
            continue
        if not in_range:
            continue
        if line.lstrip().startswith("#") or (line.strip().startswith("**") and line.strip().endswith("**")):
            under_breaking = bool(_BREAKING.search(line))
        names = _idents(line)
        every |= names
        if under_breaking or _BREAKING.search(line):
            breaking |= names
    return Notes(True, sections, frozenset(breaking), frozenset(every))


def load_notes(path: Path, old: str, new: str) -> Notes:
    if not path.is_file():
        return Notes(False, 0, frozenset(), frozenset())
    return names_in_range(path.read_text(encoding="utf-8", errors="replace"), old, new)


def touched_identifiers(base: dict[str, bytes], patched: dict[str, bytes]) -> set[str]:
    """Identifiers on every line the patch adds or removes, in any file it writes."""
    out: set[str] = set()
    for path, new in patched.items():
        a = base.get(path, b"").decode("utf-8", "replace").splitlines()
        b = new.decode("utf-8", "replace").splitlines()
        for line in difflib.unified_diff(a, b, lineterm="", n=0):
            if line[:1] in "+-" and not line.startswith(("+++", "---")):
                out |= set(_IDENT.findall(line[1:]))
    return out


def match(notes: Notes, touched: set[str]) -> dict[str, object]:
    """The signal's row for one patch: names matched (breaking, all), or no notes."""
    if not notes.found:
        return {"notes": "no notes available"}
    if notes.sections == 0:
        return {"notes": "changelog has no entry for the bumped range"}
    return {
        "notes": "found",
        "sections": notes.sections,
        "breaking_names": len(notes.breaking),
        "all_names": len(notes.all),
        "matched_breaking": sorted(notes.breaking & touched),
        "matched_all": sorted(notes.all & touched),
    }
