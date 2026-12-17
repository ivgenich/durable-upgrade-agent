"""Third-party content stays out of committed run records: a real-suite record names each patched file by hash.

A real case's files belong to its upstream project. A record keeps, for each file the patch wrote, only its path,
sha256 and size, plus the project, commit and licence (`ThirdParty`). The human fix (the reference agent) is
named by the sha256 of DepBench's `solution/code.patch`: `ddra-bench cases validate` fetches the case again and
can recompute it. A model's patch is our own output, so a paid run also keeps it as a unified diff against the
case's files (`patch_diff`); its context and removed lines are the only upstream text in a record. Scoring reads
none of this: it uses only the outcome fields.
"""

import difflib
import hashlib
from collections.abc import Mapping

from ddra.bench.records import FileFingerprint, ThirdParty
from ddra.core import text_lines

DIFF_CONTEXT = 3
# A model diff is kept only while the upstream text it carries stays small (tests/unit/test_results_no_third_party.py):
# its context and removed lines are the upstream file's own lines.
MAX_DIFF_CHARS = 8 * 1024
MAX_UPSTREAM_DIFF_CHARS = 2 * 1024


def fingerprints(files: Mapping[str, bytes]) -> list[FileFingerprint]:
    return [
        FileFingerprint(path=p, sha256=hashlib.sha256(d).hexdigest(), size=len(d)) for p, d in sorted(files.items())
    ]


def third_party(
    *, repo: str, commit: str, license_id: str, files: Mapping[str, bytes], fix_patch_sha256: str | None = None
) -> ThirdParty:
    return ThirdParty(
        repo=repo, commit=commit, license=license_id, files=fingerprints(files), fix_patch_sha256=fix_patch_sha256
    )


def unified(base: Mapping[str, bytes], patch: Mapping[str, bytes]) -> str:
    """A unified diff from each file's base bytes (missing: a new file) to the patch's bytes."""
    out: list[str] = []
    for path in sorted(patch):
        before = base.get(path)
        a = text_lines.keepends(before.decode("utf-8", "replace")) if before is not None else []
        b = text_lines.keepends(patch[path].decode("utf-8", "replace"))
        old = f"a/{path}" if before is not None else "/dev/null"
        out.extend(difflib.unified_diff(a, b, old, f"b/{path}", n=DIFF_CONTEXT))
    return "".join(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n" for line in out)


def upstream_chars(diff: str) -> int:
    """Characters in the diff's context and removed lines (16 characters or longer): text from the upstream file."""
    lines = (line[1:].strip() for line in diff.splitlines() if line[:1] in (" ", "-") and not line.startswith("--- "))
    return sum(len(line) for line in lines if len(line) >= 16)


def keepable(diff: str) -> str | None:
    """The diff if it may go in a committed record; None (hashes only, like the human fix) if it carries too much
    upstream text, e.g. a model that rewrote most of an upstream test file."""
    return diff if len(diff) <= MAX_DIFF_CHARS and upstream_chars(diff) <= MAX_UPSTREAM_DIFF_CHARS else None
