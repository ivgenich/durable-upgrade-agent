"""Read which files a unified diff touches. Diffs come from DepBench: untrusted text, parsed only."""

import itertools
import re
from dataclasses import dataclass
from pathlib import PurePosixPath

_HEADER = re.compile(r"^diff --git a/(\S+) b/(\S+)$", re.M)
_DELETED = re.compile(r"^deleted file mode ", re.M)


class DiffError(ValueError):
    """A diff names a path we refuse to touch (absolute, `..`, backslash) or cannot be read."""


@dataclass(frozen=True, slots=True)
class Touched:
    path: str
    deleted: bool


def safe_rel(path: str) -> bool:
    pure = PurePosixPath(path)
    return bool(path) and not pure.is_absolute() and ".." not in pure.parts and "\\" not in path and "\0" not in path


def touched(diff: str) -> list[Touched]:
    """Every file a `git diff` changes, in order, with whether the diff deletes it. Renames count by new path."""
    out: list[Touched] = []
    starts = [m.start() for m in _HEADER.finditer(diff)] + [len(diff)]
    for start, end in itertools.pairwise(starts):
        block = diff[start:end]
        match = _HEADER.match(block)
        assert match is not None
        for path in {match.group(1), match.group(2)}:
            if not safe_rel(path):
                raise DiffError(f"unsafe path in diff: {path!r}")
        out.append(Touched(match.group(2), bool(_DELETED.search(block.split("\n@@", 1)[0]))))
    return out


def paths(diff: str) -> list[str]:
    return [t.path for t in touched(diff)]
