"""The values inside a repository's own secret files (core/secret_paths.py), to mask wherever else they appear: a test
that prints `process.env` shows them in no form core/secret_text.py could know.

A value counts when it stands under a name such as `API_KEY` or `password` and mixes letters and digits, or when it
looks random whatever its name. Others are left alone: masking a host, a file name or a model's name everywhere would
hide ordinary text and break the repair.
"""

import re
from collections.abc import Iterable
from typing import Any

import re2

from ddra.core import secret_text

MAX_BYTES = 2_000_000  # of one secret file
MAX_VALUES = 2_000  # of one repository
MIN_NAMED = 12
MIN_ANY = 20
_MEMORY = 64 << 20  # bytes RE2 may use

# One part of the name must be one of these: AUTHOR, KEYCLOAK_HOST and MONKEY are no secrets.
_SECRET_PARTS = frozenset(
    {"key", "keys", "apikey", "secret", "secrets", "token", "tokens", "pass", "password", "passwd", "passphrase"}
    | {"pwd", "auth", "cred", "creds", "credential", "credentials", "private", "salt", "dsn", "session", "cookie"}
    | {"signature", "webhook"}
)
_PART = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+")
# `NAME=value`, `name: value`, `"name": "value"`, `.netrc`'s `password value`.
_PAIR = re.compile(
    r"""(?<![\w.-])(?:([\w.-]{1,100}+)["']?[ \t]{0,20}+[=:][ \t]{0,20}+|(password|account)[ \t]{1,20}+)"""
    r"""(?:"([^"\n]{1,4000}+)"|'([^'\n]{1,4000}+)'|([^\s"',;#}]{1,4000}+))"""
)
_PUBLIC = re.compile(r"-----BEGIN (?:TRUSTED )?(?:CERTIFICATE|PUBLIC KEY)-----[^-]{0,20000}+")
_WORDS = re.compile(r"""[^\s"',;:@(){}\[\]]{20,4000}+""")
_PGPASS = re.compile(r"^[^:\s]{1,255}+:[0-9*]{1,5}+:[^:\s]{1,255}+:[^:\s]{1,255}+:(\S{1,1000}+)$", re.MULTILINE)
_WORDY = re.compile(r"[A-Za-z]*+[0-9]{0,4}+")
_PLAIN = re.compile(r"[A-Za-z0-9+/_-]++={0,2}")  # base64 padding at the end; `--size=4096` is no value


def _decode(data: bytes) -> str:
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace")
    return data.decode("utf-8-sig", errors="replace")


def _secret_name(name: str) -> bool:
    return any(part.lower() in _SECRET_PARTS for part in _PART.findall(name))


def _wordy(value: str) -> bool:
    """A host, a path, an address, a version: words with a small number at most, joined by `.`, `/`, `-`, `_`, `@`."""
    parts = [part for part in re.split(r"[./_@-]", value) if part]
    return len(parts) > 1 and all(_WORDY.fullmatch(part) for part in parts)


def _password(value: str) -> bool:
    """A value to believe under a secret's name."""
    mixed = re.search(r"[A-Za-z]", value) is not None and re.search(r"[0-9]", value) is not None
    placeholder = re.search(r"\$[{(]|^<.*>$|^\{\{", value) is not None
    usable = len(value) >= MIN_NAMED and not re.search(r"\s", value) and "://" not in value
    return mixed and usable and not placeholder and not _wordy(value)


def _random(word: str) -> bool:
    """Long, no dots or spaces, and as mixed as a generated value: three digits or more, with capitals and small
    letters both or enough letters and digits to be a hex or base-36 value."""
    if len(word) < MIN_ANY or not _PLAIN.fullmatch(word) or _wordy(word):
        return False
    digits = len(re.findall(r"[0-9]", word))
    both = re.search(r"[A-Z]", word) is not None and re.search(r"[a-z]", word) is not None
    return digits >= 3 and secret_text.random_looking(word) and (both or digits * 5 >= len(word))


def values_in(data: bytes) -> frozenset[str]:
    """The values of one secret file."""
    if len(data) > MAX_BYTES:
        return frozenset()
    text = _PUBLIC.sub("", _decode(data))
    found = {text[start:end] for start, end in secret_text.spans(text)}
    for name, word, *shapes in _PAIR.findall(text):
        value = next((s for s in shapes if s), "").strip()
        if (word or _secret_name(name)) and _password(value):
            found.add(value)
    found |= {value for value in _PGPASS.findall(text) if _password(value)}
    for word in _WORDS.findall(text):
        found |= {w for w in (word, word.partition("=")[2]) if _random(w)}
    # A key block is known by its rows: elsewhere they may stand in another dress.
    rows = {row.strip() for value in found if "\n" in value for row in value.splitlines()}
    return frozenset(v for v in found | {r for r in rows if _random(r)} if "\n" not in v)


class Masker:
    """Masks a fixed set of values, all in one pass over the text."""

    def __init__(self, values: Iterable[str]) -> None:
        longest_first = sorted(set(values), key=lambda v: (-len(v), v))[:MAX_VALUES]
        self.values = tuple(longest_first)
        self._pattern: Any = None
        if longest_first:
            options = re2.Options()
            options.log_errors = False
            options.max_mem = _MEMORY
            self._pattern = re2.compile("|".join(re2.escape(v) for v in longest_first), options)

    def spans(self, text: str) -> secret_text.Spans:
        if self._pattern is None:
            return []
        clean = text.encode(errors="replace").decode()  # RE2 takes no lone surrogate; the length stays
        return [m.span() for m in self._pattern.finditer(clean)]
