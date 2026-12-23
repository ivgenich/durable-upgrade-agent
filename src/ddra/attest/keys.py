"""The Ed25519 key that signs approval records, and the public keys a verifier is given.

The private key is an unencrypted PKCS#8 PEM file only its owner may read (mode 0600 or 0400). It is read once, at the
start of the service, and never written to a log, an error, the database or a command line: every message here names
the path only. A key's id is "sha256:" and the SHA-256 of the public key (SubjectPublicKeyInfo, DER).
"""

import hashlib
import os
import re
import stat
from dataclasses import dataclass, field
from pathlib import Path

from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    NoEncryption,
    PrivateFormat,
    PublicFormat,
    load_pem_private_key,
    load_pem_public_key,
)

MAX_KEY_BYTES = 16_384
_PUBLIC = re.compile(rb"-----BEGIN PUBLIC KEY-----[A-Za-z0-9+/=\s]+-----END PUBLIC KEY-----")


class AttestKeyError(RuntimeError):
    """The key file cannot be used. The message names the file and why, never its content."""


def key_id(key: Ed25519PublicKey) -> str:
    der = key.public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)
    return f"sha256:{hashlib.sha256(der).hexdigest()}"


@dataclass(frozen=True)
class SigningKey:
    key_id: str
    _key: Ed25519PrivateKey = field(repr=False)

    def sign(self, message: bytes) -> bytes:
        return self._key.sign(message)

    def public_pem(self) -> str:
        return self._key.public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo).decode()


def _read(path: Path, *, private: bool) -> bytes:
    """Opened once, and checked on that open file."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOCTTY)  # NONBLOCK: a FIFO cannot hang the open
    except OSError as exc:
        raise AttestKeyError(f"key file {path}: cannot read it ({type(exc).__name__})") from None
    try:
        mode = os.fstat(fd).st_mode
        if not stat.S_ISREG(mode):
            raise AttestKeyError(f"key file {path}: not a regular file (is the key there?)")
        if private and mode & 0o077:
            raise AttestKeyError(f"key file {path}: mode {mode & 0o777:04o} lets others at it, make it 0600")
        return os.read(fd, MAX_KEY_BYTES)
    except OSError as exc:
        raise AttestKeyError(f"key file {path}: cannot read it ({type(exc).__name__})") from None
    finally:
        os.close(fd)


def load_private(path: Path) -> SigningKey:
    try:
        key = load_pem_private_key(_read(path, private=True), password=None)
    except ValueError, TypeError, UnsupportedAlgorithm:  # TypeError: it has a password
        raise AttestKeyError(f"key file {path}: not an unencrypted private key in PEM form") from None
    if not isinstance(key, Ed25519PrivateKey):
        raise AttestKeyError(f"key file {path}: not an Ed25519 key (`ddra-admin attest keygen` makes one)")
    return SigningKey(key_id(key.public_key()), key)


def load_public(path: Path) -> Ed25519PublicKey:
    """The one public key in the file. Text around it, such as the id `keygen` prints, is allowed."""
    data = _read(path, private=False)
    if b"PRIVATE KEY" in data:
        raise AttestKeyError(f"key file {path}: this holds a private key; a verifier needs the public one only")
    found = _PUBLIC.findall(data)
    if len(found) != 1:
        raise AttestKeyError(f"key file {path}: expected one public key in PEM form, found {len(found)}")
    try:
        key = load_pem_public_key(found[0])
    except ValueError, UnsupportedAlgorithm:
        raise AttestKeyError(f"key file {path}: the public key in it cannot be read") from None
    if not isinstance(key, Ed25519PublicKey):
        raise AttestKeyError(f"key file {path}: not an Ed25519 public key")
    return key


def generate(path: Path) -> SigningKey:
    """A new key in a new file, mode 0600. An existing file, or a link of that name, is never touched."""
    key = Ed25519PrivateKey.generate()
    pem = key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption())
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    except FileExistsError:
        raise AttestKeyError(f"{path} is there already, and is left as it is: name a new file") from None
    except OSError as exc:
        raise AttestKeyError(f"{path}: cannot make the file ({type(exc).__name__})") from None
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(pem)
            out.flush()
            os.fsync(out.fileno())
    except OSError as exc:
        path.unlink(missing_ok=True)  # ours: O_EXCL made it
        raise AttestKeyError(f"{path}: cannot write the key ({type(exc).__name__})") from None
    return SigningKey(key_id(key.public_key()), key)
