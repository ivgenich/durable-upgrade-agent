"""Encrypt and authenticate a dump before it leaves the host: AES-256-GCM with a 32-byte key kept in a file.

Why authenticate: the dump holds DBOS workflow state, stored with Python pickle (docs/DECISIONS.md, "DBOS state is
trusted"). A dump someone changed and we restored could run code in the service. The GCM tag fails for any change
made without the key, so `open_copy` refuses the file and writes no dump. Whoever holds the key can make a file that
passes: keep the key as safe as the database itself (docs/THREAT_MODEL.md).

File layout: MAGIC, a random 12-byte nonce, the dump's name (2-byte length, UTF-8), the ciphertext, the 16-byte tag.
Everything before the ciphertext is authenticated too, so a copy cannot be passed off under another dump's name.
The plaintext of a failed open goes only to a 0600 temporary file, which is deleted; the output name appears only
after the tag passed.
"""

import os
import secrets
import stat
from pathlib import Path
from typing import BinaryIO

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

MAGIC = b"DDRA-OFFHOST-1\n"
NONCE_BYTES = 12
TAG_BYTES = 16
KEY_BYTES = 32
CHUNK = 1 << 20


class EnvelopeError(RuntimeError):
    """The key or a copy cannot be used. The message never holds the key."""


def load_key(path: Path) -> bytes:
    """64 hex characters (`openssl rand -hex 32`). The file is opened once and checked on that open file: it must be
    a regular file that no group or other user may read. /dev/null (the compose default) is refused as not set."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)  # NONBLOCK: a FIFO cannot hang the open
    except OSError as exc:
        raise EnvelopeError(f"backup copy key file {path}: cannot read it ({type(exc).__name__})") from None
    try:
        mode = os.fstat(fd).st_mode
        if not stat.S_ISREG(mode):
            raise EnvelopeError(f"backup copy key file {path}: not a regular file (is the key set?)")
        if mode & 0o077:
            raise EnvelopeError(f"backup copy key file {path}: mode {mode & 0o777:o}, make it 0600")
        raw = os.read(fd, 1024)
    finally:
        os.close(fd)
    try:
        key = bytes.fromhex(raw.decode("ascii").strip())
    except ValueError:  # UnicodeDecodeError included
        key = b""
    if len(key) != KEY_BYTES:
        raise EnvelopeError(f"backup copy key file {path}: expected {KEY_BYTES * 2} hex characters")
    return key


def is_sealed(path: Path) -> bool:
    """True when the file starts like one of our encrypted copies."""
    with path.open("rb") as f:
        return f.read(len(MAGIC)) == MAGIC


def _header(nonce: bytes, name: str) -> bytes:
    raw = name.encode()
    if not raw or len(raw) > 0xFFFF:
        raise EnvelopeError("a copy needs a name of 1 to 65535 bytes")
    return MAGIC + nonce + len(raw).to_bytes(2, "big") + raw


def _private(path: Path) -> BinaryIO:
    path.unlink(missing_ok=True)
    return os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb")


def seal(src: Path, dst: Path, key: bytes, name: str) -> None:
    """Encrypt `src` into `dst` (0600), bound to `name`."""
    nonce = secrets.token_bytes(NONCE_BYTES)
    header = _header(nonce, name)
    enc = Cipher(algorithms.AES(key), modes.GCM(nonce)).encryptor()
    enc.authenticate_additional_data(header)
    try:
        with src.open("rb") as inp, _private(dst) as out:
            out.write(header)
            while chunk := inp.read(CHUNK):
                out.write(enc.update(chunk))
            out.write(enc.finalize())
            out.write(enc.tag)
    except BaseException:
        dst.unlink(missing_ok=True)
        raise


def _read_header(f: BinaryIO) -> tuple[bytes, str, bytes]:
    if f.read(len(MAGIC)) != MAGIC:
        raise EnvelopeError("not an off-host copy made by ddra (wrong header)")
    nonce = f.read(NONCE_BYTES)
    size = f.read(2)
    if len(nonce) != NONCE_BYTES or len(size) != 2:
        raise EnvelopeError("the copy is cut short")
    raw = f.read(int.from_bytes(size, "big"))
    try:
        name = raw.decode()
    except UnicodeDecodeError:
        raise EnvelopeError("the copy's header is damaged") from None
    return nonce, name, MAGIC + nonce + size + raw


def open_copy(src: Path, dst: Path, key: bytes, *, expect_name: str | None = None) -> str:
    """Check and decrypt `src` into `dst` (0600). Returns the dump name the copy carries. Raises EnvelopeError, and
    leaves no `dst`, when the tag fails (a changed copy or another key) or the name is not `expect_name`."""
    partial = dst.with_name(dst.name + ".partial")
    try:
        with src.open("rb") as f:
            nonce, name, header = _read_header(f)
            if expect_name is not None and name != expect_name:
                raise EnvelopeError(f"the copy says it is {name!r}, not {expect_name!r}")
            body = src.stat().st_size - len(header) - TAG_BYTES
            if body < 0:
                raise EnvelopeError("the copy is cut short")
            f.seek(len(header) + body)
            tag = f.read(TAG_BYTES)
            f.seek(len(header))
            dec = Cipher(algorithms.AES(key), modes.GCM(nonce, tag)).decryptor()
            dec.authenticate_additional_data(header)
            with _private(partial) as out:
                left = body
                while left > 0:
                    chunk = f.read(min(CHUNK, left))
                    if not chunk:
                        raise EnvelopeError("the copy is cut short")
                    left -= len(chunk)
                    out.write(dec.update(chunk))
                try:
                    out.write(dec.finalize())
                except InvalidTag:
                    raise EnvelopeError(
                        "the copy failed its integrity check: it was changed, or this is not its key. Not restored."
                    ) from None
        partial.rename(dst)
    except BaseException:
        partial.unlink(missing_ok=True)
        raise
    return name
