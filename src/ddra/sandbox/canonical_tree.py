"""The canonical tree: the control plane's copy of the source the agent reads and edits.

It is loaded into memory once from a host checkout and never executed. Sandbox volumes are built from it,
so nothing a container does can change it. Agent edits are kept apart from the base, which makes
`patch()` exactly the agent's bytes.
"""

import hashlib
import os
import posixpath
import stat
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

from ddra.core import path_policy, secret_paths, secret_text, secret_values
from ddra.core.path_policy import PolicyError
from ddra.ecosystems import dispatch

SKIP_DIRS = frozenset({".git", "node_modules"})
MAX_EDIT_BYTES = 1_000_000
MAX_LINKS = 20
MIN_ROW = 12  # characters: a shorter line of a hidden key is not looked for by itself
MAX_REFUSALS = 16  # write allowlists kept, oldest dropped (at most a few thousand paths each, no file content)
DEPS_TEXT_SUFFIXES = frozenset({".py", ".pyi", ".md", ".rst", ".txt"})

_refusals: dict[str, Callable[[str], str | None]] = {}  # a digest of a tree's base files -> its write allowlist
_refusals_lock = threading.Lock()  # the runs of one process use the cache from several threads


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class StaleEditError(RuntimeError):
    """The file changed since the agent read it (`before_sha256` does not match)."""


@dataclass(frozen=True)
class BaseFile:
    content: bytes
    sha256: str
    executable: bool


@dataclass(frozen=True)
class ReadResult:
    path: str
    content: bytes
    sha256: str


@dataclass(frozen=True)
class Patch:
    files: dict[str, bytes]
    patch_sha256: str


@dataclass(frozen=True)
class Entry:
    """One item for a sandbox volume: a regular file (content) or a symlink (link_target)."""

    path: str
    content: bytes = b""
    executable: bool = False
    link_target: str | None = None


class CanonicalTree:
    def __init__(self, files: dict[str, BaseFile], symlinks: dict[str, str], deps_snapshot: Path | None = None):
        self._base = dict(files)
        self._symlinks = dict(symlinks)
        self._edits: dict[str, bytes] = {}
        self._known_masker: tuple[tuple[str, ...], secret_values.Masker] | None = None
        self.deps_snapshot = deps_snapshot
        # The ecosystem decides the write allowlist and which paths read from the install snapshot (dispatch).
        read = self._base_bytes
        found = dispatch.classify({p: f.content for p, f in self._base.items() if "/" not in p}, read=read)
        self.layout = found
        self.ecosystem = dispatch.ecosystem_of(found)
        self.test_cmd = dispatch.test_cmd(self.ecosystem, found)  # the repo's own command from .github/ddra.toml
        self.npm_runner = dispatch.npm_runner(read) if self.ecosystem == "npm" else None  # from the base files

    @cached_property
    def write_refusal(self) -> Callable[[str], str | None]:
        """Why a path may not be written, or None. Worked out from the base files on the earliest write, and kept for
        other trees with the same files: a run builds the same tree in several steps, and the search can take
        seconds. It depends on nothing else, so a replayed step gets the same answer."""
        digest = hashlib.sha256()
        for path, file in sorted(self._base.items()):
            name = path.encode("utf-8", "surrogatepass")  # a file name need not be valid UTF-8
            digest.update(b"%d:%b%b" % (len(name), name, file.sha256.encode()))
        key = digest.hexdigest()
        with _refusals_lock:
            known = _refusals.get(key)
        if known is None:  # searched outside the lock: another tree need not wait for it
            known = dispatch.write_refusal_for(self.layout, self._base_bytes, self._base.keys())
            with _refusals_lock:
                while len(_refusals) >= MAX_REFUSALS:
                    del _refusals[next(iter(_refusals))]
                _refusals[key] = known
        return known

    @cached_property
    def _linked_secrets(self) -> frozenset[str]:
        """What the links with a secret file's name point at: `.env -> conf/prod` makes `conf/prod` one too."""
        found: set[str] = set()
        for path in self._symlinks:
            here = path if secret_paths.read_refusal(path) is not None else ""
            for _ in range(MAX_LINKS if here else 0):  # a link may point at a link, or through a linked folder
                parts = here.split("/")
                heads = ["/".join(parts[:i]) for i in range(1, len(parts) + 1)]
                link = next((h for h in heads if h in self._symlinks), None)
                if link is None:
                    found.add(here)
                    break
                target = posixpath.join(posixpath.dirname(link), self._symlinks[link], here[len(link) + 1 :])
                here = posixpath.normpath(target)
        return frozenset(found)

    def read_refusal(self, rel: str) -> str | None:
        """Why the model may not read this normalised path, or None (core/secret_paths.py)."""
        if rel in self._linked_secrets:
            return secret_paths.refusal_text(rel)
        return secret_paths.read_refusal(rel)

    @cached_property
    def _own_values(self) -> frozenset[str]:
        held = [f.content for p, f in self._base.items() if self.read_refusal(p) is not None]
        return frozenset(value for content in held for value in secret_values.values_in(content))

    def _masker(self) -> secret_values.Masker:
        """The repository's own values, and the secrets that stood in a file before it was edited: an edit next to a
        token must not make it look like something else."""
        edited = tuple(sorted(p for p in self._edits if p in self._base))
        if self._known_masker is None or self._known_masker[0] != edited:
            was = [self._base[p].content.decode(errors="replace") for p in edited]
            before = {text[a:b] for text in was for a, b in secret_text.spans(text)}
            rows = {row.strip() for value in before for row in value.splitlines()}
            masker = secret_values.Masker(self._own_values | {r for r in rows if len(r) >= MIN_ROW})
            self._known_masker = (edited, masker)
        return self._known_masker[1]

    def masked(self, text: str) -> str:
        """`text` without secrets (core/secret_text.py), this repository's own values included."""
        return secret_text.mask(text, self.secret_spans(text))

    def secret_spans(self, text: str) -> secret_text.Spans:
        return secret_text.joined([*secret_text.spans(text), *self._masker().spans(text)])

    def masked_output(self, tail: str) -> str:
        """The same for the tail of a command's output, whose first word may be half a token."""
        return self.masked(secret_text.without_cut_word(tail))

    def _base_bytes(self, rel: str) -> bytes | None:
        found = self._base.get(rel)
        return found.content if found is not None else None  # symlinks are kept apart (_symlinks), never read

    @classmethod
    def from_dir(cls, root: Path) -> CanonicalTree:
        """Snapshot a host checkout (without .git and node_modules). Symlinks are recorded, never followed.

        A missing root raises: os.walk would silently yield nothing, and an empty tree looks like a valid project.
        """
        if not root.is_dir():
            raise FileNotFoundError(f"checkout not found: {root}")
        files: dict[str, BaseFile] = {}
        links: dict[str, str] = {}
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            here = Path(dirpath)
            link_dirs = [d for d in dirnames if (here / d).is_symlink()]
            dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and d not in link_dirs)
            for name in [*filenames, *link_dirs]:
                full = here / name
                rel = full.relative_to(root).as_posix()
                info = full.lstat()
                if stat.S_ISLNK(info.st_mode):
                    links[rel] = str(full.readlink())
                elif stat.S_ISREG(info.st_mode):
                    data = full.read_bytes()
                    files[rel] = BaseFile(data, sha256(data), bool(info.st_mode & stat.S_IXUSR))
        return cls(files, links)

    def base_digest(self) -> str:
        """One hash of the base tree (paths, bytes, modes, symlinks; not edits), to tell two checkouts apart."""
        digest = hashlib.sha256()
        for entry in self.entries(with_edits=False):
            kind = b"l" if entry.link_target is not None else b"x" if entry.executable else b"f"
            for chunk in (kind, entry.path.encode(), (entry.link_target or "").encode(), entry.content):
                digest.update(len(chunk).to_bytes(8, "big"))
                digest.update(chunk)
        return digest.hexdigest()

    def base_sha256(self, path: str) -> str | None:
        found = self._base.get(path_policy.normalize(path))
        return found.sha256 if found else None

    def base_bytes(self, path: str) -> bytes | None:
        """A base file's bytes (no edits), or None when the base has no regular file there."""
        found = self._base.get(path_policy.normalize(path))
        return found.content if found else None

    def is_base_link(self, path: str) -> bool:
        return path_policy.normalize(path) in self._symlinks

    def list_files(self) -> list[str]:
        return sorted(set(self._base) | set(self._edits))

    def deps_files(self) -> Iterator[str]:
        """Installed-package files `search_code` also searches, after the repository: Python only (site-packages
        from the post-install snapshot, text and source files), in a stable order. npm searches no node_modules."""
        if self.ecosystem not in dispatch.PYTHON or self.deps_snapshot is None:
            return
        root = self.deps_snapshot / "site-packages"
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            dirnames[:] = sorted(d for d in dirnames if d != "__pycache__")
            for name in sorted(filenames):
                if Path(name).suffix in DEPS_TEXT_SUFFIXES or name == "METADATA":
                    yield (Path(dirpath) / name).relative_to(self.deps_snapshot).as_posix()

    def read(self, path: str) -> ReadResult:
        rel = path_policy.normalize(path)
        if dispatch.is_deps_path(self.ecosystem, rel):
            if self.deps_snapshot is None:
                raise PolicyError("dependencies are not installed yet")
            data = path_policy.resolve_under(self.deps_snapshot, rel).read_bytes()
        elif rel in self._symlinks or self._under_symlink(rel):
            raise PolicyError(f"symlinks are not followed: {rel}")
        elif rel in self._edits:
            data = self._edits[rel]
        elif rel in self._base:
            data = self._base[rel].content
        else:
            raise FileNotFoundError(rel)
        return ReadResult(rel, data, sha256(data))

    def edit(self, path: str, content: bytes, *, before_sha256: str) -> str:
        """write() for the model's edit_file: only a file the base tree has. A new file could stand in for a protected
        one (`setup.js` next to `setup.ts`), and the write allowlist knows only the files of the base tree."""
        rel = path_policy.normalize(path)
        if self.write_refusal(rel) is None and rel not in self._base:
            raise PolicyError(f"{rel} is not in the repository; the agent may not create files")
        return self.write(rel, content, before_sha256=before_sha256)

    def write(self, path: str, content: bytes, *, before_sha256: str | None) -> str:
        """Apply a finished patch, or edit() for the agent. `before_sha256` is the hash that was read (None for a new
        file: a human fix or a scripted patch may add one)."""
        rel = path_policy.normalize(path)
        if (why := self.write_refusal(rel)) is not None:
            raise PolicyError(why)
        if rel in self._symlinks or self._under_symlink(rel):
            raise PolicyError(f"symlinks are not followed: {rel}")
        if len(content) > MAX_EDIT_BYTES:
            raise PolicyError(f"edit too large: {len(content)} bytes")
        current = self._current_sha(rel)
        if current != before_sha256:
            raise StaleEditError(f"{rel} changed since it was read; read it again")
        base = self._base.get(rel)
        if base is not None and base.content == content:
            self._edits.pop(rel, None)
        else:
            self._edits[rel] = content
        return sha256(content)

    def patch(self) -> Patch:
        """The agent's edits as {path: bytes} and a hash that depends only on paths and bytes."""
        digest = hashlib.sha256()
        for rel in sorted(self._edits):
            data = self._edits[rel]
            for chunk in (rel.encode(), data):
                digest.update(len(chunk).to_bytes(8, "big"))
                digest.update(chunk)
        return Patch(dict(sorted(self._edits.items())), digest.hexdigest())

    def entries(self, *, with_edits: bool = True) -> Iterator[Entry]:
        """Everything a sandbox volume needs, in a stable order."""
        for rel in sorted(set(self._base) | (set(self._edits) if with_edits else set())):
            base = self._base.get(rel)
            data = self._edits[rel] if with_edits and rel in self._edits else base.content if base else b""
            yield Entry(rel, data, executable=bool(base and base.executable))
        for rel, target in sorted(self._symlinks.items()):
            yield Entry(rel, link_target=target)

    def _current_sha(self, rel: str) -> str | None:
        if rel in self._edits:
            return sha256(self._edits[rel])
        base = self._base.get(rel)
        return base.sha256 if base else None

    def _under_symlink(self, rel: str) -> bool:
        parts = rel.split("/")
        return any("/".join(parts[:i]) in self._symlinks for i in range(1, len(parts)))
