"""The encrypted copy: it opens with its key, and any change, another key, a cut file or another name is refused
with no dump left behind."""

import os
from pathlib import Path

import pytest

from ddra.offhost import envelope
from ddra.offhost.envelope import EnvelopeError

from .helpers import KEY_HEX, key_file

KEY = bytes.fromhex(KEY_HEX)
NAME = "ddra-20261220T031500Z.dump"


def _sealed(tmp: Path, data: bytes = b"PGDMP" + os.urandom(3000)) -> tuple[Path, bytes]:
    src = tmp / NAME
    src.write_bytes(data)
    out = tmp / (NAME + ".enc")
    envelope.seal(src, out, KEY, NAME)
    return out, data


def test_a_sealed_copy_opens_with_its_key_and_hides_the_dump(tmp_path: Path) -> None:
    sealed, data = _sealed(tmp_path)
    assert sealed.stat().st_mode & 0o777 == 0o600
    assert b"PGDMP" not in sealed.read_bytes()
    assert envelope.is_sealed(sealed)
    out = tmp_path / "opened.dump"
    assert envelope.open_copy(sealed, out, KEY, expect_name=NAME) == NAME
    assert out.read_bytes() == data
    assert out.stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize("where", ["header name", "body", "tag"])
def test_a_changed_byte_anywhere_is_refused_and_leaves_nothing(tmp_path: Path, where: str) -> None:
    sealed, _ = _sealed(tmp_path)
    raw = bytearray(sealed.read_bytes())
    at = {"header name": len(envelope.MAGIC) + envelope.NONCE_BYTES + 2, "body": 200, "tag": len(raw) - 1}[where]
    raw[at] ^= 1
    sealed.write_bytes(bytes(raw))
    out = tmp_path / "opened.dump"
    with pytest.raises(EnvelopeError):
        envelope.open_copy(sealed, out, KEY)
    assert not out.exists()
    assert list(tmp_path.glob("*.partial")) == []


def test_another_key_is_refused(tmp_path: Path) -> None:
    sealed, _ = _sealed(tmp_path)
    with pytest.raises(EnvelopeError, match="integrity check"):
        envelope.open_copy(sealed, tmp_path / "o.dump", bytes(32))


def test_a_cut_copy_is_refused(tmp_path: Path) -> None:
    sealed, _ = _sealed(tmp_path)
    sealed.write_bytes(sealed.read_bytes()[:-40])
    with pytest.raises(EnvelopeError):
        envelope.open_copy(sealed, tmp_path / "o.dump", KEY)
    assert not (tmp_path / "o.dump").exists()


def test_a_copy_under_another_name_is_refused(tmp_path: Path) -> None:
    sealed, _ = _sealed(tmp_path)
    with pytest.raises(EnvelopeError, match="says it is"):
        envelope.open_copy(sealed, tmp_path / "o.dump", KEY, expect_name="ddra-20261221T031500Z.dump")


def test_a_plain_file_is_not_a_copy(tmp_path: Path) -> None:
    plain = tmp_path / "x.dump"
    plain.write_bytes(b"PGDMP plain")
    assert not envelope.is_sealed(plain)
    with pytest.raises(EnvelopeError, match="wrong header"):
        envelope.open_copy(plain, tmp_path / "o.dump", KEY)


def test_the_key_file_must_be_private_and_the_right_length(tmp_path: Path) -> None:
    assert envelope.load_key(key_file(tmp_path)) == KEY
    with pytest.raises(EnvelopeError, match="mode 640"):
        envelope.load_key(key_file(tmp_path, mode=0o640))
    with pytest.raises(EnvelopeError, match="64 hex"):
        envelope.load_key(key_file(tmp_path, text="abcd"))
    with pytest.raises(EnvelopeError, match="cannot read"):
        envelope.load_key(tmp_path / "missing.key")


def test_an_error_never_shows_the_key(tmp_path: Path) -> None:
    secret = "zz" + KEY_HEX[2:]  # not hex: refused
    with pytest.raises(EnvelopeError) as info:
        envelope.load_key(key_file(tmp_path, text=secret))
    assert secret not in str(info.value)
