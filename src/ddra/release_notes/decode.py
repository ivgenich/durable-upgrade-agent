"""Bytes or API text to a Python string, or a refusal. The opening rule every release-notes input meets.

Rules, in order:
- huge: more than `MAX_RAW_BYTES` bytes is refused (`too_large`); nothing past the limit is read.
- encodings: a UTF-16 or UTF-32 byte-order mark, or bytes that are not strict UTF-8, is refused (`not_utf8`).
  Strict UTF-8 also refuses encoded surrogates (`ED A0 80`) and overlong forms. A UTF-8 BOM is dropped.
- binary: a NUL byte, or C0/C1 controls (other than tab, CR and LF) above `MAX_CONTROL_SHARE`, is refused (`binary`).
- lone surrogates: text from an API (a JSON body can carry `"\\ud800"`) holding a surrogate is refused
  (`lone_surrogate`). Nothing is replaced or guessed.
"""

import unicodedata
from dataclasses import dataclass

from ddra.release_notes.limits import MAX_CONTROL_SHARE, MAX_RAW_BYTES

_WIDE_BOMS = (b"\x00\x00\xfe\xff", b"\xff\xfe\x00\x00", b"\xfe\xff", b"\xff\xfe")
_ALLOWED_CONTROLS = frozenset("\t\n\r")


@dataclass(frozen=True)
class Decoded:
    text: str | None
    refusal: str | None = None  # too_large, not_utf8, binary, lone_surrogate


def from_bytes(raw: bytes) -> Decoded:
    if len(raw) > MAX_RAW_BYTES:
        return Decoded(None, "too_large")
    if raw.startswith(_WIDE_BOMS):
        return Decoded(None, "not_utf8")
    if b"\x00" in raw:
        return Decoded(None, "binary")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return Decoded(None, "not_utf8")
    return _checked(text.removeprefix("﻿"))


def from_text(text: str) -> Decoded:
    """Text that arrived already decoded (a GitHub release body). Same rules, measured on its UTF-8 size."""
    if any(0xD800 <= ord(c) <= 0xDFFF for c in text):
        return Decoded(None, "lone_surrogate")
    return from_bytes(text.encode("utf-8"))


def _checked(text: str) -> Decoded:
    controls = sum(1 for c in text if c not in _ALLOWED_CONTROLS and unicodedata.category(c) == "Cc")
    if "\x00" in text or (text and controls / len(text) > MAX_CONTROL_SHARE):
        return Decoded(None, "binary")
    return Decoded(text)
