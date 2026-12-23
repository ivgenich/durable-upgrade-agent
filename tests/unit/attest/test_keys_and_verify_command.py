"""Key files, and `ddra-admin attest keygen` and `verify`: no settings, no database, no network, and the exit codes."""

import io
import json
import os
import socket
import stat
from pathlib import Path
from typing import NoReturn

import pytest
from cryptography.hazmat.primitives.asymmetric.ec import SECP256R1, generate_private_key
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import (
    BestAvailableEncryption,
    Encoding,
    NoEncryption,
    PrivateFormat,
    PublicFormat,
)

from ddra.admin.cli import main
from ddra.app import attest_loop
from ddra.app.main import create_app
from ddra.attest import dsse, keys
from ddra.attest.keys import AttestKeyError
from ddra.console.errors import explain
from ddra.core.config import Settings
from tests.attest_seed import COMMIT, Git, make_facts, payload


def _no_settings() -> NoReturn:
    raise AssertionError("the settings were read")


def _run(*args: object) -> tuple[int, str]:
    out = io.StringIO()
    try:
        code = main(["attest", *map(str, args)], settings=_no_settings, out=out)
    except SystemExit as exc:
        return int(str(exc.code)), out.getvalue()
    return code, out.getvalue()


@pytest.fixture(autouse=True)
def _offline(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_args: object, **_kw: object) -> NoReturn:
        raise AssertionError("a connection was opened")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setenv("DDRA_DATABASE_URL_FILE", "/nonexistent")  # would stop every command that reads settings


def test_keygen_writes_a_private_file_once_and_prints_the_public_half(tmp_path: Path) -> None:
    file = tmp_path / "attest.pem"
    old = os.umask(0)
    try:
        code, said = _run("keygen", file)
    finally:
        os.umask(old)
    assert code == 0
    assert stat.S_IMODE(file.stat().st_mode) == 0o600
    made = file.read_bytes()
    assert "PRIVATE" not in said
    assert made.split(b"\n")[1].decode() not in said
    public = tmp_path / "attest.pub"
    public.write_text(said)  # as `keygen FILE > attest.pub` leaves it
    key = keys.load_private(file)
    assert keys.key_id(keys.load_public(public)) == key.key_id
    assert key.key_id in said
    assert "PRIVATE" not in repr(key)
    assert _run("keygen", file)[0] == 1
    assert file.read_bytes() == made
    link = tmp_path / "link.pem"
    link.symlink_to(tmp_path / "elsewhere.pem")
    assert _run("keygen", link)[0] == 1
    assert not (tmp_path / "elsewhere.pem").exists()


def _pem(key: Ed25519PrivateKey, password: bytes | None = None) -> bytes:
    how = NoEncryption() if password is None else BestAvailableEncryption(password)
    return key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, how)


BAD_KEYS = {
    "wrong type": (generate_private_key(SECP256R1()).private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()),
                   0o600, "not an Ed25519 key"),
    "with a password": (_pem(Ed25519PrivateKey.generate(), b"hunter2"), 0o600, "not an unencrypted private key"),
    "public": (Ed25519PrivateKey.generate().public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo),
               0o600, "not an unencrypted private key"),
    "nonsense": (b"SECRET-NONSENSE", 0o600, "not an unencrypted private key"),
    "group-readable": (_pem(Ed25519PrivateKey.generate()), 0o640, "mode 0640 lets others at it, make it 0600"),
    "world-readable": (_pem(Ed25519PrivateKey.generate()), 0o604, "mode 0604"),
}  # fmt: skip


@pytest.mark.parametrize("name", BAD_KEYS)
def test_a_bad_key_file_stops_the_start_in_plain_words(tmp_path: Path, name: str) -> None:
    data, mode, why = BAD_KEYS[name]
    file = tmp_path / "k.pem"
    file.write_bytes(data)
    file.chmod(mode)
    with pytest.raises(AttestKeyError, match=why) as err:
        create_app(Settings(attest_key_path=file, repos="acme/widget"), engine=object())  # type: ignore[arg-type]
    assert explain(err.value) == str(err.value)
    assert "SECRET" not in str(err.value)
    assert data.split(b"\n")[min(1, data.count(b"\n"))].decode() not in str(err.value)


def test_a_missing_key_a_folder_and_dev_null_are_named(tmp_path: Path) -> None:
    for path, why in (
        (tmp_path / "none", "FileNotFoundError"),
        (tmp_path, "not a regular"),
        (Path("/dev/null"), "is the key there"),
    ):
        with pytest.raises(AttestKeyError, match=why):
            keys.load_private(path)


def test_blank_or_unset_means_off() -> None:
    assert Settings(attest_key_path="").attest_key_path is None  # type: ignore[arg-type]
    assert attest_loop.build(Settings()) is None


@pytest.fixture
def pair(tmp_path: Path) -> tuple[keys.SigningKey, Path]:
    key = keys.generate(tmp_path / "signer.pem")
    public = tmp_path / "signer.pub"
    public.write_text(key.public_pem())
    return key, public


def test_verify_says_what_was_proved_and_exits_by_it(tmp_path: Path, pair: tuple[keys.SigningKey, Path]) -> None:
    key, public = pair
    file = tmp_path / "r.json"
    line = json.dumps(dsse.sign(payload(), key))
    file.write_text(line + "\n")
    code, said = _run("verify", file, "--key", public)
    assert code == 0
    assert "record 1: GOOD" in said
    assert 'approved by "maintainer" (GitHub user id 41) in comment 1234' in said
    assert "The commit itself was not read" in said
    assert "Not proved: that the approver's GitHub account" in said
    assert _run("verify", file, "--key", public, "--commit", COMMIT)[0] == 0
    code, said = _run("verify", file, "--key", public, "--commit", "c" * 40)
    assert code == 1
    assert "of another commit" in said
    file.write_text(json.dumps(json.loads(line), indent=2))
    assert _run("verify", file, "--key", public)[0] == 0
    file.write_text(line + "\n" + line.replace('"payload": "ey', '"payload": "eY') + "\n")
    code, said = _run("verify", file, "--key", public)
    assert code == 1
    assert "record 1: GOOD" in said
    assert "record 2: NOT GOOD" in said
    file.write_text("\n")
    assert _run("verify", file, "--key", public)[0] == 1


def test_verify_with_a_checkout(tmp_path: Path, pair: tuple[keys.SigningKey, Path]) -> None:
    key, public = pair
    repo = Git(tmp_path / "c").init()
    head = repo.commit({"src/greet.js": ("100644", b"old")})
    commit = repo.commit({"src/greet.js": ("100644", b"fmt.format(name);\n")}, head)
    file = tmp_path / "r.json"
    file.write_text(json.dumps(dsse.sign(payload(make_facts(head=head, commit=commit)), key)))
    code, said = _run("verify", file, "--key", public, "--repo-dir", repo.dir)
    assert code == 0
    assert "the commit holds exactly the recorded patch" in said
    evil = repo.commit({"src/greet.js": ("100644", b"evil")}, head)
    file.write_text(json.dumps(dsse.sign(payload(make_facts(head=head, commit=evil)), key)))
    code, said = _run("verify", file, "--key", public, "--repo-dir", repo.dir)
    assert code == 1
    assert "  proved: " not in said


def test_a_wrong_call_exits_2(
    tmp_path: Path, pair: tuple[keys.SigningKey, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    key, public = pair
    file = tmp_path / "r.json"
    file.write_text(json.dumps(dsse.sign(payload(), key)))
    for args in (
        ("verify", file),
        ("verify", tmp_path / "none", "--key", public),
        ("verify", file, "--key", tmp_path / "none"),
        ("verify", file, "--key", file),
        ("verify", file, "--key", public, "--repo-dir", tmp_path),
        ("frobnicate",),
        ("export",),
    ):
        assert _run(*args)[0] == 2, args
    capsys.readouterr()
    assert _run("verify", file, "--key", tmp_path / "signer.pem") == (2, "")
    assert "holds a private key" in capsys.readouterr().err


def test_a_refused_keygen_writes_nothing_to_stdout(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """stdout is redirected to the public key's file: an error there would replace the key that verifiers need."""
    assert _run("keygen", tmp_path / "a.key")[0] == 0
    assert _run("keygen", tmp_path / "a.key") == (1, "")
    assert "already" in capsys.readouterr().err
    assert _run("keygen", tmp_path / "no-folder" / "a.key") == (1, "")
