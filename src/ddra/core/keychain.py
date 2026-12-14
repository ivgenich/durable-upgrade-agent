"""Secrets from the macOS Keychain, used when DDRA_SECRETS=keychain.

Each secret is a generic password with service "ddra" and the account set to its name below, read with
`security find-generic-password -s ddra -a <name> -w`. The item is created by the `security` tool itself
(`ddra-mac secrets set`), so the same tool reads it later without a Keychain prompt.

Values never reach argv, a log line or an error message: a write sends its command on `security -i`'s stdin with the
value as hex (`-X`), and every error text is masked first. A value with a newline (the App's PEM key) is stored as
`b64:<base64>`, because `security -w` prints such data as hex instead of text.

Every call goes through an injected runner, so tests never touch a real Keychain.
"""

import base64
import subprocess
from collections.abc import Callable
from dataclasses import dataclass

from pydantic import SecretStr

from ddra.core.config import Settings

SERVICE = "ddra"
# Keychain account name -> Settings field.
NAMES: dict[str, str] = {
    "github-private-key": "github_private_key",
    "anthropic-api-key": "anthropic_api_key",
    "webhook-secret": "webhook_secret",
}
NOT_FOUND = 44  # `security` exits 44 when the item is not in the keychain
B64_PREFIX = "b64:"
MASK = "***"


@dataclass(frozen=True)
class Ran:
    returncode: int
    stdout: bytes
    stderr: bytes


Runner = Callable[[list[str], bytes | None], Ran]


class KeychainError(RuntimeError):
    """`security` failed. The message is masked: it never carries a secret value."""


def run_security(argv: list[str], stdin: bytes | None) -> Ran:
    done = subprocess.run(argv, input=stdin, capture_output=True, timeout=30, check=False)  # noqa: S603 - fixed argv
    return Ran(done.returncode, done.stdout, done.stderr)


def mask(text: str, *values: str) -> str:
    """`text` with every non-empty value (and each of its lines, for a multi-line key) replaced by ***."""
    pieces = {v for value in values if value for v in (value, *value.splitlines()) if len(v.strip()) >= 4}
    for piece in sorted(pieces, key=len, reverse=True):
        text = text.replace(piece, MASK)
    return text


def check_name(name: str) -> str:
    if name not in NAMES:
        raise KeychainError(f"unknown secret {name!r}: use one of {', '.join(NAMES)}")
    return name


def read(name: str, run: Runner = run_security) -> str | None:
    """The secret's value, or None when the Keychain has no such item."""
    argv = ["security", "find-generic-password", "-s", SERVICE, "-a", check_name(name), "-w"]
    done = run(argv, None)
    if done.returncode == NOT_FOUND:
        return None
    if done.returncode != 0:
        # stderr names the item at most; stdout (which could hold a value) is never shown.
        detail = mask(done.stderr.decode(errors="replace"), done.stdout.decode(errors="replace")).strip()
        raise KeychainError(f"security could not read {name} (exit {done.returncode}): {detail[:300]}")
    value = done.stdout.decode().removesuffix("\n")
    if value.startswith(B64_PREFIX):
        value = base64.b64decode(value.removeprefix(B64_PREFIX)).decode()
    return value


def stored_form(value: str) -> str:
    """What goes into the Keychain: the value itself, or `b64:<base64>` when it has a newline or other control
    characters (which `security -w` would print as hex)."""
    if value.isprintable():
        return value
    return B64_PREFIX + base64.b64encode(value.encode()).decode()


def write(name: str, value: str, run: Runner = run_security) -> None:
    """Add or update the item. The value goes over stdin as hex: never on argv, where `ps` would show it."""
    if not value:
        raise KeychainError("refusing to store an empty value")
    stored = stored_form(value)
    hex_value = stored.encode().hex()
    command = f"add-generic-password -U -s {SERVICE} -a {check_name(name)} -X {hex_value}\n"
    done = run(["security", "-i"], command.encode())
    err = done.stderr.decode(errors="replace").strip()
    if done.returncode != 0 or err:
        detail = mask(err + " " + done.stdout.decode(errors="replace"), value, stored, hex_value).strip()
        raise KeychainError(f"security could not store {name} (exit {done.returncode}): {detail[:300]}")


def apply(settings: Settings, run: Runner = run_security) -> Settings:
    """With DDRA_SECRETS=keychain, the settings with each secret the Keychain holds filled in (a Keychain value wins
    over the environment). Otherwise the settings unchanged. A missing item leaves the field as it was, so
    `missing_for_service` still names it."""
    if settings.secrets != "keychain":
        return settings
    found: dict[str, SecretStr] = {}
    for name, field in NAMES.items():
        value = read(name, run)
        if value is not None:
            found[field] = SecretStr(value)
    return settings.model_copy(update=found)
