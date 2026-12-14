"""Secrets from the macOS Keychain, with `security` injected: no real Keychain is read or written."""

import io
from dataclasses import dataclass, field

import pytest
from pydantic import SecretStr

from ddra.core import keychain
from ddra.core.config import Settings, missing_for_service
from ddra.core.keychain import KeychainError, Ran
from ddra.mac import cli

PEM = "-----BEGIN RSA PRIVATE KEY-----\nMIIEow-not-a-real-key-AAAA\nQUJDRA==\n-----END RSA PRIVATE KEY-----"
API_KEY = "sk-ant-test-0123456789"
NO_FILES = ("/does-not-exist.env",)


@dataclass
class FakeSecurity:
    """`security` over a dict; records every argv and stdin it was given."""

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
        words = stdin.decode().split()
        assert words[:2] == ["add-generic-password", "-U"]
        self.items[words[words.index("-a") + 1]] = bytes.fromhex(words[words.index("-X") + 1]).decode()
        return Ran(0, b"", b"")


def _settings(**kw: object) -> Settings:
    return Settings(_env_file=NO_FILES, **kw)  # type: ignore[call-arg,arg-type]


def test_write_sends_the_value_on_stdin_as_hex_never_on_argv() -> None:
    sec = FakeSecurity()
    keychain.write("anthropic-api-key", API_KEY, sec)
    argv, stdin = sec.calls[0]
    assert argv == ["security", "-i"]
    assert stdin is not None
    assert API_KEY not in " ".join(argv)
    assert API_KEY not in stdin.decode()  # hex only
    assert keychain.read("anthropic-api-key", sec) == API_KEY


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
    assert API_KEY.encode().hex() not in str(info.value)


def test_unknown_names_are_refused() -> None:
    with pytest.raises(KeychainError, match="unknown secret"):
        keychain.read("aws-key", FakeSecurity())


def test_keychain_mode_fills_the_settings_and_env_mode_leaves_them() -> None:
    sec = FakeSecurity({"github-private-key": PEM, "anthropic-api-key": API_KEY, "webhook-secret": "whsec-k"})
    plain = _settings(github_app_id=1, github_app_slug="x")
    assert keychain.apply(plain, sec) is plain
    assert sec.calls == []
    filled = keychain.apply(_settings(github_app_id=1, github_app_slug="x", secrets="keychain"), sec)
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
    }


def test_ddra_mac_secrets_set_reads_stdin_and_never_prints_the_value() -> None:
    sec = FakeSecurity()
    out = io.StringIO()
    assert (
        cli.main(["secrets", "set", "anthropic-api-key"], stdin=io.StringIO(API_KEY + "\n"), out=out, security=sec) == 0
    )
    assert sec.items["anthropic-api-key"] == API_KEY
    assert API_KEY not in out.getvalue()
    out = io.StringIO()
    cli.main(["secrets", "list"], out=out, security=sec)
    assert "anthropic-api-key: stored" in out.getvalue()
    assert "webhook-secret: missing" in out.getvalue()
    assert API_KEY not in out.getvalue()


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
    assert sec.items["webhook-secret"] == "whsec-typed"


def test_poll_mode_needs_repos_and_no_webhook_secret() -> None:
    s = _settings(
        github_app_id=1,
        github_app_slug="x",
        github_private_key=SecretStr(PEM),
        anthropic_api_key=SecretStr(API_KEY),
        ingest="poll",
    )
    assert missing_for_service(s) == ["DDRA_REPOS"]
    ready = s.model_copy(update={"repos": "me/a, me/b,me/a"})
    assert missing_for_service(ready) == []
    assert ready.repo_list == ("me/a", "me/b")
    with pytest.raises(ValueError, match="owner/name"):
        _settings(repos="just-a-name")
