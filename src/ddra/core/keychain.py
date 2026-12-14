"""Secrets from the macOS Keychain, used when DDRA_SECRETS=keychain.

Each secret is a generic password with service "ddra" and the account set to its name below, read with
`security find-generic-password -s ddra -a <name> -w`. The item is created by the `security` tool itself
(`ddra-mac secrets set`), so the same tool reads it later without a Keychain prompt.

Values never reach argv, a log line or an error message. A write sends one command line on `security -i`'s stdin
with the value stored as `b64:<base64>`: one token with no space or quote, and no newline (`security -w` would print
a multi-line value as hex). `security -i` reads at most 4095 bytes per line and runs the rest of a longer line as a
second command (measured on macOS 27 with read-only `find-generic-password` probes: a 4095-byte line runs as one
command, 4096 splits). A cut line would store a truncated value, and `-U` would overwrite a good item with it. So a
command line longer than LINE_MAX is refused before anything is sent: a 2048-bit PEM (GitHub App keys) makes a line
of about 2,300 bytes; a 4096-bit PEM does not fit. After a write the item is read back and compared by SHA-256, so
any truncation fails loudly. Error text is masked: every run of MASK_MIN characters taken from the value, in any of
its encodings, is replaced.

Every call goes through an injected runner, so tests never touch a real Keychain.
"""

import base64
import hashlib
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
MASK_MIN = 8  # the shortest piece of a secret that is masked in error text
LINE_MAX = 4000  # security -i splits lines past 4095 bytes (see above); keep a margin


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


def _forms(value: str) -> list[str]:
    """The value in every encoding that could show up in `security`'s output."""
    raw = value.encode()
    b64 = base64.b64encode(raw).decode()
    stored = B64_PREFIX + b64
    return [value, stored, b64, raw.hex(), stored.encode().hex()]


def mask(text: str, *values: str) -> str:
    """`text` with every run of at least MASK_MIN characters that occurs in a value (or its base64 or hex form)
    replaced by ***: a cut-off piece of a key is masked as well as the whole key."""
    forms = [f for v in values if v for f in _forms(v)]
    if not forms:
        return text
    out: list[str] = []
    i = 0
    while i < len(text):
        n = 0
        while i + n < len(text) and any(text[i : i + n + 1] in f for f in forms):
            n += 1
        if n >= MASK_MIN:
            out.append(MASK)
            i += n
        else:
            out.append(text[i])
            i += 1
    return "".join(out)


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
    """What goes into the Keychain: `b64:<base64>`, one token that `security -i` cannot split or misquote.
    (Items stored as plain text by an earlier version still read back as they are.)"""
    return B64_PREFIX + base64.b64encode(value.encode()).decode()


def write(name: str, value: str, run: Runner = run_security) -> None:
    """Add or update the item, then read it back and compare. The value goes over stdin, never on argv (where
    `ps` would show it), on one line no longer than LINE_MAX."""
    if not value:
        raise KeychainError("refusing to store an empty value")
    stored = stored_form(value)
    command = f"add-generic-password -U -s {SERVICE} -a {check_name(name)} -w {stored}"
    if len(command.encode()) > LINE_MAX:
        raise KeychainError(
            f"{name} is too long to store through `security -i` ({len(value.encode())} bytes; at most about "
            f"{(LINE_MAX - 80) * 3 // 4} fit). Nothing was written."
        )
    done = run(["security", "-i"], (command + "\n").encode())
    err = done.stderr.decode(errors="replace").strip()
    if done.returncode != 0 or err:
        detail = mask(err + " " + done.stdout.decode(errors="replace"), value).strip()
        raise KeychainError(f"security could not store {name} (exit {done.returncode}): {detail[:300]}")
    back = read(name, run)
    if back is None or hashlib.sha256(back.encode()).digest() != hashlib.sha256(value.encode()).digest():
        got = "nothing" if back is None else f"{len(back.encode())} bytes"
        raise KeychainError(f"{name} did not read back as written ({got}, expected {len(value.encode())} bytes)")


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
