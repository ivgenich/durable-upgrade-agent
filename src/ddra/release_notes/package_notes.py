"""The bumped package's own release notes, read from the round's node_modules snapshot (the new version, installed
from the PR head's lockfile). Only text already on disk is read: nothing is fetched.

A notes file is one at the top of the package folder that `channel.is_release_notes` accepts, and a plain file:
no symlink, in a package folder that is no symlink either. Of several, the one whose name sorts lowest is taken.
Its bytes are read up to MAX_RAW_BYTES + 1, so a larger file still reaches `clean`, which refuses it.
"""

from dataclasses import dataclass
from pathlib import Path

from ddra.release_notes import channel, rx
from ddra.release_notes.limits import MAX_RAW_BYTES

# An npm package name: optional @scope/, then a name. No `..`, no other slashes, no leading dot.
_NAME = rx.compile(r"^(?:@[A-Za-z0-9_-][A-Za-z0-9._-]{0,213}/)?[A-Za-z0-9_-][A-Za-z0-9._-]{0,213}$")


@dataclass(frozen=True)
class Found:
    notes: bytes | None  # None: no notes, see `why`
    why: str  # our own text: where they came from, or why there are none


def read(snapshot: Path, package: str) -> Found:
    """The notes of `package` in `snapshot` (the folder holding node_modules)."""
    if not _NAME.search(package) or ".." in package:
        return Found(None, "the package name is not one the gate reads")
    modules = snapshot / "node_modules"
    if not modules.is_dir():
        return Found(None, "the round's dependency snapshot is gone, so the notes were not read")
    folder = modules / package
    if not folder.is_dir() or folder.is_symlink() or modules.resolve() not in folder.resolve().parents:
        return Found(None, "the package is not in the round's dependency snapshot")
    for f in sorted(folder.iterdir(), key=lambda p: p.name):
        if channel.is_release_notes(f.name) and f.is_file() and not f.is_symlink():
            with f.open("rb") as fh:
                return Found(fh.read(MAX_RAW_BYTES + 1), "read from the installed package")
    return Found(None, "the package ships no release notes")
