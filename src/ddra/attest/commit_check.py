"""Does the commit a record names hold exactly the approved patch? Worked out from the commit's own objects.

The commit must have one parent, the approved head. Between the two trees, exactly the files of the patch may differ,
each a regular file whose mode did not change, with the recorded size and SHA-256. The patch hash is computed again
from those files with the function the approval uses (core/patch_hash.py). There is no rename or line-ending logic: a
rename is a deleted file and an added one, and contents are compared as raw bytes.
"""

import hashlib
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from ddra.attest import git_objects
from ddra.attest.git_objects import ObjectError, Objects
from ddra.attest.statement import Statement
from ddra.attest.strict_json import shown
from ddra.core.patch_hash import patch_sha256

# GitHub's createCommitOnBranch keeps the mode of a file it changes (tried on 2026-12-23: a 100755 file stayed 100755).
FILE, EXECUTABLE, LINK, FOLDER, MODULE = b"100644", b"100755", b"120000", b"40000", b"160000"
KINDS = {LINK: "a symlink", MODULE: "a submodule"}
OLD_FORMS = {b"040000": FOLDER, b"100664": FILE}  # old tools wrote these; git reads them as the same modes
MAX_DEPTH = 200


@dataclass(frozen=True)
class Entry:
    mode: bytes
    oid: str


def problems(checkout: Path, record: Statement) -> list[str]:
    """What does not match; empty: everything does. Raises CheckoutError for a folder that is no checkout."""
    with git_objects.opened(checkout, record.commit) as objects:
        try:
            return _problems(objects, record)
        except ObjectError as exc:
            return [str(exc)]


def _problems(objects: Objects, record: Statement) -> list[str]:
    tree, parents = _commit(objects, record.commit)
    if parents != [record.approved_head]:
        return [f"the commit's parent is not the approved head {record.approved_head}"]
    before, _ = _commit(objects, record.approved_head)
    found: list[str] = []
    stated = {f.path.encode(): f for f in record.files}
    contents: dict[str, bytes] = {}
    changed = dict(_changes(objects, before, tree, b"", 0))
    for path, (old, new) in sorted(changed.items()):
        name = shown(path.decode("utf-8", "backslashreplace"))
        if (why := _refusal(old, new)) is not None:
            found.append(f"{name}: {why}")
        elif path not in stated:
            found.append(f"{name}: changed, and not in the approved patch")
        else:
            assert new is not None
            file = stated[path]
            data = contents[file.path] = objects.read(new.oid, "blob")
            if len(data) != file.size or hashlib.sha256(data).hexdigest() != file.sha256:
                found.append(f"{name}: its content is not the approved one")
    found += [f"{shown(f.path)}: in the approved patch, and not changed" for p, f in stated.items() if p not in changed]
    if not found and patch_sha256(contents) != record.patch_sha256:
        found.append("the patch hash worked out from the commit is not the approved one")
    return found


def _refusal(old: Entry | None, new: Entry | None) -> str | None:
    """A change no approved patch can make: it holds contents of regular files and nothing else."""
    if new is None:
        return "deleted (or renamed), which the approved patch does not say"
    if new.mode not in (FILE, EXECUTABLE):
        return f"now {KINDS.get(new.mode, 'an entry of an unknown kind')}, not a regular file"
    if old is None:
        return None if new.mode == FILE else "added as an executable file, which the approved patch does not say"
    if old.mode != new.mode:
        return f"its mode went from {old.mode.decode()} to {new.mode.decode()}, which the approved patch does not say"
    return None


def _commit(objects: Objects, oid: str) -> tuple[str, list[str]]:
    lines = objects.read(oid, "commit").split(b"\n\n", 1)[0].split(b"\n")
    if not lines[0].startswith(b"tree "):
        raise ObjectError(f"commit {oid} has no tree")
    parents = []
    for line in lines[1:]:
        if not line.startswith(b"parent "):
            break
        parents.append(line[7:].decode("ascii", "replace"))
    return _oid(lines[0][5:], oid), parents


def _oid(raw: bytes, near: str) -> str:
    text = raw.decode("ascii", "replace")
    if len(text) != len(near) or not set(text) <= set("0123456789abcdef"):
        raise ObjectError(f"object {near} names an object in a form we do not know")
    return text


def _tree(objects: Objects, oid: str) -> dict[bytes, Entry]:
    data, width, at = objects.read(oid, "tree"), len(oid) // 2, 0
    out: dict[bytes, Entry] = {}
    while at < len(data):
        space, end = data.find(b" ", at), data.find(b"\0", at)
        if not at < space < end or end + 1 + width > len(data):
            raise ObjectError(f"tree {oid} is damaged")
        name = data[space + 1 : end]
        if not name or b"/" in name or name in out:
            raise ObjectError(f"tree {oid} has a name git would not write")
        mode = data[at:space]
        out[name] = Entry(OLD_FORMS.get(mode, mode), data[end + 1 : end + 1 + width].hex())
        at = end + 1 + width
    return out


Change = tuple[bytes, tuple[Entry | None, Entry | None]]


def _changes(objects: Objects, old: str | None, new: str | None, base: bytes, depth: int) -> Iterator[Change]:
    """Every path that is not a folder and differs between two trees. A folder on one side only is walked too."""
    if depth > MAX_DEPTH:
        raise ObjectError(f"folders nested more than {MAX_DEPTH} deep")
    before, after = (_tree(objects, oid) if oid is not None else {} for oid in (old, new))
    for name in sorted({*before, *after}):
        a, b = before.get(name), after.get(name)
        if a == b:
            continue
        path = base + name
        folders = [e.oid if e is not None and e.mode == FOLDER else None for e in (a, b)]
        if any(folders):
            yield from _changes(objects, folders[0], folders[1], path + b"/", depth + 1)
        files = tuple(e if e is not None and e.mode != FOLDER else None for e in (a, b))
        if any(files):
            yield path, (files[0], files[1])
