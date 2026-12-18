"""Secrets from the macOS Keychain, with `security` injected: no real Keychain is read or written."""

import io
from dataclasses import dataclass, field

import pytest
from pydantic import SecretStr

from ddra.core import keychain
from ddra.core.config import Settings, missing_for_service
from ddra.core.keychain import KeychainError, Ran
from ddra.mac import cli

BIG_PEM = "-----BEGIN RSA PRIVATE KEY-----\n" + "\n".join(["A" * 64] * 25) + "\n-----END RSA PRIVATE KEY-----"
HUGE_PEM = "-----BEGIN RSA PRIVATE KEY-----\n" + "\n".join(["B" * 64] * 50) + "\n-----END RSA PRIVATE KEY-----"
PEM = "-----BEGIN RSA PRIVATE KEY-----\nMIIEow-not-a-real-key-AAAA\nQUJDRA==\n-----END RSA PRIVATE KEY-----"
API_KEY = "sk-ant-test-0123456789"
NO_FILES = ("/does-not-exist.env",)


SPLIT = 4095  # real `security -i` runs the bytes after this as a new command (measured, read-only probes)


@dataclass
class FakeSecurity:
    """`security` over a dict; records every argv and stdin it was given. Its `-i` mode cuts input lines the way
    the real tool does: a line past SPLIT bytes runs as a cut command plus an "unknown command" for the rest."""

    items: dict[str, str] = field(default_factory=dict)
    calls: list[tuple[list[str], bytes | None]] = field(default_factory=list)
    fail_with: Ran | None = None

    def __call__(self, argv: list[str], stdin: bytes | None) -> Ran:
        self.calls.append((argv, stdin))
        if self.fail_with is not None:
            return self.fail_with
        if argv[:2] == ["security", "find-generic-password"]:
            name = argv[argv.index("-a") + 1]
            if name not in self.items:
                return Ran(44, b"", b"security: SecKeychainSearchCopyNext: The specified item could not be found.\n")
            return Ran(0, self.items[name].encode() + b"\n", b"")
        assert argv == ["security", "-i"]
        assert stdin is not None
        rc, err = 0, b""
        for line in stdin.split(b"\n"):
            pieces = [line[i : i + SPLIT] for i in range(0, len(line), SPLIT)]
            for k, piece in enumerate(pieces):
                if k:
                    rc, err = 1, err + b'security: unknown command "' + piece + b'"\n'
                    continue
                self._add(piece.decode().split())
        return Ran(rc, b"", err)

    def _add(self, words: list[str]) -> None:
        assert words[:2] == ["add-generic-password", "-U"]
        name = words[words.index("-a") + 1]
        if "-w" in words:
            self.items[name] = words[words.index("-w") + 1]
        else:
            hexed = words[words.index("-X") + 1]
            self.items[name] = bytes.fromhex(hexed[: len(hexed) // 2 * 2]).decode(errors="replace")


def _settings(**kw: object) -> Settings:
    return Settings(_env_file=NO_FILES, **kw)  # type: ignore[call-arg,arg-type]


def test_write_sends_the_value_on_stdin_never_on_argv() -> None:
    sec = FakeSecurity()
    keychain.write("anthropic-api-key", API_KEY, sec)
    argv, stdin = sec.calls[0]
    assert argv == ["security", "-i"]
    assert stdin is not None
    assert all(API_KEY not in a and keychain.stored_form(API_KEY) not in a for a in argv)
    assert stdin.count(b"\n") == 1  # one command line
    assert keychain.read("anthropic-api-key", sec) == API_KEY


def test_a_real_size_app_key_fits_on_one_line_and_reads_back_whole() -> None:
    """GitHub App keys are 2048-bit RSA: a PEM of about 1,679 bytes. Hex (the first version) made a 4,545-byte line,
    which `security -i` cut, storing a truncated key."""
    sec = FakeSecurity()
    keychain.write("github-private-key", BIG_PEM, sec)
    line = sec.calls[0][1]
    assert line is not None
    assert len(line) < SPLIT
    assert keychain.read("github-private-key", sec) == BIG_PEM


def test_a_value_too_long_for_one_line_is_refused_before_anything_is_sent() -> None:
    sec = FakeSecurity({"github-private-key": keychain.stored_form("the good old key")})
    with pytest.raises(KeychainError, match="too long") as info:
        keychain.write("github-private-key", HUGE_PEM, sec)
    assert sec.calls == []  # the good item is untouched
    assert keychain.read("github-private-key", sec) == "the good old key"
    assert HUGE_PEM[40:60] not in str(info.value)


def test_a_cut_write_fails_loudly_and_shows_no_piece_of_the_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """If a line were ever cut anyway, the read-back catches it, and the "unknown command" echo of the cut-off
    tail is masked."""
    monkeypatch.setattr(keychain, "LINE_MAX", 10**6)
    sec = FakeSecurity()
    with pytest.raises(KeychainError) as info:
        keychain.write("github-private-key", HUGE_PEM, sec)
    text = str(info.value)
    b64 = keychain.stored_form(HUGE_PEM)
    assert not any(b64[i : i + keychain.MASK_MIN] in text for i in range(len(b64) - keychain.MASK_MIN))
    sec = FakeSecurity()
    monkeypatch.setattr(sec, "_add", lambda words: sec.items.update({"github-private-key": "b64:QUJD"}))
    with pytest.raises(KeychainError, match="did not read back"):
        keychain.write("github-private-key", BIG_PEM, sec)


def test_mask_hides_any_long_piece_of_the_value() -> None:
    secret = "sk-ant-api03-ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    text = keychain.mask(f"error near {secret[5:20]} and {secret.encode().hex()[6:40]} ok", secret)
    assert secret[5:20] not in text
    assert secret.encode().hex()[6:40] not in text
    assert text.startswith("error near ***")
    assert text.endswith(" ok")


def test_a_multi_line_pem_round_trips_through_base64() -> None:
    sec = FakeSecurity()
    keychain.write("github-private-key", PEM, sec)
    assert sec.items["github-private-key"].startswith(keychain.B64_PREFIX)
    assert keychain.read("github-private-key", sec) == PEM


def test_a_missing_item_is_none_and_an_error_is_masked() -> None:
    assert keychain.read("webhook-secret", FakeSecurity()) is None
    leaky = FakeSecurity(fail_with=Ran(1, API_KEY.encode(), f"boom {API_KEY}".encode()))
    with pytest.raises(KeychainError) as info:
        keychain.read("anthropic-api-key", leaky)
    assert API_KEY not in str(info.value)
    with pytest.raises(KeychainError) as info:
        keychain.write("anthropic-api-key", API_KEY, leaky)
    assert API_KEY not in str(info.value)
    assert API_KEY[3:15] not in str(info.value)


def test_unknown_names_are_refused() -> None:
    with pytest.raises(KeychainError, match="unknown secret"):
        keychain.read("aws-key", FakeSecurity())


def test_keychain_mode_fills_the_settings_and_env_mode_leaves_them() -> None:
    sec = FakeSecurity({"github-private-key": PEM, "anthropic-api-key": API_KEY, "webhook-secret": "whsec-k"})
    plain = _settings(github_app_id=1, github_app_slug="x", repos="me/a")
    assert keychain.apply(plain, sec) is plain
    assert sec.calls == []
    filled = keychain.apply(
        _settings(github_app_id=1, github_app_slug="x", secrets="keychain", repos="me/a", budget_usd_per_day=5.0), sec
    )
    assert filled.anthropic_api_key is not None
    assert filled.anthropic_api_key.get_secret_value() == API_KEY
    assert filled.github_private_key is not None
    assert filled.github_private_key.get_secret_value() == PEM
    assert API_KEY not in repr(filled)
    assert PEM.splitlines()[1] not in repr(filled)
    assert missing_for_service(filled) == []  # the Keychain key replaces DDRA_GITHUB_PRIVATE_KEY_PATH


def test_a_secret_missing_from_the_keychain_is_still_named_as_missing() -> None:
    filled = keychain.apply(_settings(github_app_id=1, github_app_slug="x", secrets="keychain"), FakeSecurity())
    assert set(missing_for_service(filled)) == {
        "DDRA_GITHUB_PRIVATE_KEY_PATH",
        "DDRA_WEBHOOK_SECRET",
        "ANTHROPIC_API_KEY",
        "DDRA_REPOS or DDRA_REPO_SETTINGS",  # the allowlist, in webhook mode too
        "DDRA_BUDGET_USD_PER_DAY",  # a daily cap, with no default amount
    }


def test_ddra_mac_secrets_set_reads_stdin_and_never_prints_the_value() -> None:
    sec = FakeSecurity()
    out = io.StringIO()
    assert (
        cli.main(["secrets", "set", "anthropic-api-key"], stdin=io.StringIO(API_KEY + "\n"), out=out, security=sec) == 0
    )
    assert keychain.read("anthropic-api-key", sec) == API_KEY
    assert API_KEY not in out.getvalue()
    out = io.StringIO()
    cli.main(["secrets", "list"], out=out, security=sec)
    assert "anthropic-api-key: stored" in out.getvalue()
    assert "webhook-secret: missing" in out.getvalue()
    assert API_KEY not in out.getvalue()


def test_secrets_set_reads_a_multi_line_pem_to_the_end_and_refuses_it_from_a_terminal() -> None:
    class Tty(io.StringIO):
        def isatty(self) -> bool:
            return True

    sec = FakeSecurity()
    cli.main(
        ["secrets", "set", "github-private-key"], stdin=io.StringIO(BIG_PEM + "\n"), out=io.StringIO(), security=sec
    )
    assert keychain.read("github-private-key", sec) == BIG_PEM
    with pytest.raises(SystemExit, match="from the file"):
        cli.main(["secrets", "set", "github-private-key"], stdin=Tty(BIG_PEM), out=io.StringIO(), security=sec)


def test_secrets_set_from_a_terminal_uses_getpass(monkeypatch: pytest.MonkeyPatch) -> None:
    class Tty(io.StringIO):
        def isatty(self) -> bool:
            return True

    prompts: list[str] = []

    def typed(prompt: str) -> str:
        prompts.append(prompt)
        return "whsec-typed"

    monkeypatch.setattr("getpass.getpass", typed)
    sec = FakeSecurity()
    cli.main(["secrets", "set", "webhook-secret"], stdin=Tty(), out=io.StringIO(), security=sec)
    assert prompts
    assert keychain.read("webhook-secret", sec) == "whsec-typed"


def test_poll_mode_needs_repos_and_no_webhook_secret() -> None:
    s = _settings(
        github_app_id=1,
        github_app_slug="x",
        github_private_key=SecretStr(PEM),
        anthropic_api_key=SecretStr(API_KEY),
        ingest="poll",
    )
    assert missing_for_service(s) == ["DDRA_REPOS or DDRA_REPO_SETTINGS", "DDRA_BUDGET_USD_PER_DAY"]
    ready = s.model_copy(update={"repos": "me/a, me/b,me/a", "budget_usd_per_day": 5.0})
    assert missing_for_service(ready) == []
    assert ready.repo_list == ("me/a", "me/b")
    with pytest.raises(ValueError, match="owner/name"):
        _settings(repos="just-a-name")
