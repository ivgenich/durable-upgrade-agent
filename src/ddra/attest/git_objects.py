"""Read git objects of a checkout we do not trust, by their id, and check each against that id.

Nothing of the checkout runs or is obeyed. git is started on an empty repository of our own, in a temporary folder,
and only the checkout's object folder is given to it. So the checkout's config, hooks, attributes, filters, aliases,
replace refs, grafts and promisor remotes are never read. `git cat-file --batch` then only unpacks objects, and each
one is hashed here again: an object stored under another object's id is refused. No file is written to the checkout.

Commit ids are SHA-1 in most repositories. We do not look for SHA-1 collisions.
"""

import hashlib
import os
import shutil
import subprocess
import tempfile
import threading
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import IO

MAX_OBJECT_BYTES = 64 * 1024 * 1024
MAX_OBJECTS = 20_000
TIMEOUT_S = 120.0
_MAX_POINTER_BYTES = 8192


class CheckoutError(RuntimeError):
    """The folder is no git checkout, or git is missing: a wrong call, not a bad record."""


class ObjectError(ValueError):
    """An object is missing, damaged or too large. The message is safe to print."""


def objects_folder(checkout: Path) -> Path:
    """The object folder of a checkout, a linked worktree, or a bare repository. Read by hand: asking git would read
    the checkout's config."""
    dot = checkout / ".git"
    if dot.is_file():  # a worktree or submodule: "gitdir: <path>", and there `commondir` names the shared folder
        text = _pointer(dot)
        if not text.startswith("gitdir: "):
            raise CheckoutError(f"{dot} does not name a git folder")
        git_dir = checkout / text.removeprefix("gitdir: ")
    else:
        git_dir = dot if dot.is_dir() else checkout
    common = git_dir / "commondir"
    if common.is_file():
        git_dir = git_dir / _pointer(common)
    if not (git_dir / "HEAD").exists() or not (git_dir / "objects").is_dir():
        raise CheckoutError(f"{checkout} is not the top folder of a git checkout")
    return (git_dir / "objects").resolve()


def _pointer(path: Path) -> str:
    try:
        with path.open("rb") as f:
            return os.fsdecode(f.read(_MAX_POINTER_BYTES)).strip("\r\n")
    except OSError as exc:
        raise CheckoutError(f"cannot read {path}: {exc.strerror or type(exc).__name__}") from None


class Objects:
    """One `git cat-file --batch`, asked for one object at a time."""

    def __init__(self, ask: IO[bytes], answer: IO[bytes]) -> None:
        self._ask = ask
        self._answer = answer
        self._read = 0

    def read(self, oid: str, kind: str) -> bytes:
        self._read += 1
        if self._read > MAX_OBJECTS:
            raise ObjectError(f"more than {MAX_OBJECTS} git objects to read")
        try:
            self._ask.write(f"{oid}\n".encode())
            self._ask.flush()
            header = self._answer.readline(200).split()
        except OSError:
            header = []
        if not header:
            raise ObjectError(f"git stopped, or took over {TIMEOUT_S:.0f} seconds, at object {oid}")
        if header[-1] == b"missing":
            raise ObjectError(f"the checkout does not have the {kind} {oid} (a shallow or partial clone? fetch it)")
        if len(header) != 3 or not header[2].isdigit():
            raise ObjectError(f"git could not read object {oid}")
        size = int(header[2])
        if size > MAX_OBJECT_BYTES:
            raise ObjectError(f"object {oid} is larger than {MAX_OBJECT_BYTES} bytes")
        data = self._answer.read(size + 1)[:-1]  # git ends each object with a newline
        named = b"%b %d\0%b" % (kind.encode(), len(data), data)
        hashed = hashlib.sha1(named, usedforsecurity=False) if len(oid) == 40 else hashlib.sha256(named)
        if header[1] != kind.encode() or len(data) != size or hashed.hexdigest() != oid:
            raise ObjectError(f"object {oid} in the checkout is not the {kind} its id names")
        return data


@contextmanager
def opened(checkout: Path, oid: str) -> Iterator[Objects]:
    """`oid`: any id of the repository, for its hash (40 characters: SHA-1, 64: SHA-256)."""
    git = shutil.which("git")
    if git is None:
        raise CheckoutError("git is not installed, and a checkout cannot be read without it")
    folder = objects_folder(checkout)
    with tempfile.TemporaryDirectory(prefix="ddra-attest-") as tmp:
        env = {
            "PATH": os.environ.get("PATH", ""),
            "HOME": tmp,
            "LC_ALL": "C",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_ATTR_NOSYSTEM": "1",
            "GIT_NO_REPLACE_OBJECTS": "1",
            "GIT_NO_LAZY_FETCH": "1",
            "GIT_TERMINAL_PROMPT": "0",
        }
        kind = "sha1" if len(oid) == 40 else "sha256"
        made = subprocess.run(  # noqa: S603 - fixed argv, no shell
            [git, "init", "--quiet", "--bare", "--template=", f"--object-format={kind}", f"{tmp}/empty.git"],
            env=env, cwd=tmp, stdin=subprocess.DEVNULL, capture_output=True, check=False, timeout=TIMEOUT_S,
        )  # fmt: skip
        if made.returncode != 0:
            raise CheckoutError("git could not make an empty repository to read the checkout with (git 2.29 or later)")
        env |= {"GIT_DIR": f"{tmp}/empty.git", "GIT_OBJECT_DIRECTORY": str(folder)}
        with subprocess.Popen(  # noqa: S603 - fixed argv, no shell
            [git, "cat-file", "--batch"],
            env=env, cwd=tmp, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        ) as proc:  # fmt: skip
            timer = threading.Timer(TIMEOUT_S, proc.kill)  # a FIFO among the objects would hang it
            timer.start()
            assert proc.stdin is not None
            assert proc.stdout is not None
            try:
                yield Objects(proc.stdin, proc.stdout)
            finally:
                timer.cancel()
                proc.kill()
                with suppress(OSError):  # a request git never took
                    proc.stdin.close()
