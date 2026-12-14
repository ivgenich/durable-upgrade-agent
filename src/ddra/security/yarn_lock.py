"""yarn v1 lockfile: parse it, and check the entries a bump PR adds or changes, with the rules npm entries get.

A yarn v1 entry looks like this (keys are the specifiers that resolve to it):

    "@babel/core@^7.0.0", "@babel/core@^7.1.0":
      version "7.12.3"
      resolved "https://registry.yarnpkg.com/@babel/core/-/core-7.12.3.tgz#<sha1>"
      integrity sha512-...
      dependencies:
        ...

`yarn install --frozen-lockfile` fetches exactly the `resolved` URL. Each new or changed entry goes to a human when:
its `resolved` is not the registry tarball form (https, registry.yarnpkg.com or registry.npmjs.org, then
`<name>/-/<name>-<version>.tgz`, then at most yarn's own `#<sha1>` suffix; no `..`, no `%`, no query, no other
fragment); the tarball is not the one of the package and version the entry names; it has no integrity hash; or it
installs one package under another's name (an `npm:` alias). The lockfile has no install-script flag, unlike
package-lock.json: installs always run with --ignore-scripts. An entry the base already had, with the same name,
version, URL and integrity, is what the repo already trusts and is not checked again.
"""

import json
import re
from dataclasses import dataclass

from ddra.security.reasons import Finding, Reason

LOCKFILE = "yarn.lock"
REGISTRY_HOSTS = ("registry.yarnpkg.com", "registry.npmjs.org")
_RESOLVED = re.compile(r"https://(?:registry\.yarnpkg\.com|registry\.npmjs\.org)/(?P<path>[^#?]+)(?:#[0-9a-f]{40})?")
_FIELD = re.compile(r"^(?P<key>\"(?:[^\"\\]|\\.)*\"|[^\s\"]+)\s+(?P<value>.+)$")


class YarnLockError(ValueError):
    """The text is not a yarn v1 lockfile this parser understands."""


@dataclass(frozen=True)
class YarnEntry:
    specifiers: tuple[str, ...]  # e.g. ("@babel/core@^7.0.0", "@babel/core@^7.1.0")
    version: str | None
    resolved: str | None
    integrity: str | None

    @property
    def key(self) -> str:
        return ", ".join(self.specifiers)

    def names(self) -> set[str]:
        return {split_specifier(s)[0] for s in self.specifiers}


def split_specifier(spec: str) -> tuple[str, str]:
    """`@scope/name@^1` -> (`@scope/name`, `^1`); `name` alone -> (`name`, ``)."""
    at = spec.find("@", 1)
    return (spec, "") if at <= 0 else (spec[:at], spec[at + 1 :])


def _unquote(text: str) -> str:
    text = text.strip()
    if len(text) >= 2 and text[0] == text[-1] == '"':
        try:
            value = json.loads(text)
        except ValueError as exc:
            raise YarnLockError(f"bad quoted string {text[:80]!r}") from exc
        if not isinstance(value, str):
            raise YarnLockError(f"bad quoted string {text[:80]!r}")
        return value
    return text


def parse(data: bytes) -> dict[str, YarnEntry]:
    """Entries by their key line. Raises YarnLockError on anything unexpected (the caller makes it a finding)."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise YarnLockError("not UTF-8") from exc
    entries: dict[str, YarnEntry] = {}
    specs: tuple[str, ...] | None = None
    fields: dict[str, str] = {}

    def close() -> None:
        if specs is not None:
            entry = YarnEntry(specs, fields.get("version"), fields.get("resolved"), fields.get("integrity"))
            if entry.key in entries:
                raise YarnLockError(f"duplicate entry {entry.key[:80]!r}")
            entries[entry.key] = entry

    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.rstrip("\r")
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        indent = len(line) - len(line.lstrip(" "))
        if indent == 0:
            if not line.endswith(":"):
                raise YarnLockError(f"line {number}: entry key does not end with ':'")
            close()
            specs = tuple(_unquote(s) for s in line[:-1].split(","))
            fields = {}
            if not all(specs):
                raise YarnLockError(f"line {number}: empty specifier")
        elif specs is None or indent % 2 or "\t" in line[:indent]:
            raise YarnLockError(f"line {number}: unexpected indentation")
        elif indent == 2 and not line.endswith(":"):
            m = _FIELD.match(line.strip())
            if m is None:
                raise YarnLockError(f"line {number}: unreadable field")
            key = _unquote(m["key"])
            if key in fields:
                raise YarnLockError(f"line {number}: {key} given twice")
            fields[key] = _unquote(m["value"])
        # indent 2 ending in ':' opens a dependency map; indent 4+ lines are its entries. Neither is checked.
    close()
    return entries


def check(base_lock: bytes, head_lock: bytes) -> list[Finding]:
    """Findings for every head entry the base did not already have. Never raises: bad input is a finding."""
    findings: list[Finding] = []
    base = _parse(base_lock, "base", findings)
    head = _parse(head_lock, "head", findings)
    if base is None or head is None:
        return findings
    trusted = {_identity(e) for e in base.values()}
    for key, entry in sorted(head.items()):
        if _identity(entry) in trusted:
            continue
        findings.extend(_check_entry(key, entry))
    return findings


def _identity(entry: YarnEntry) -> tuple[tuple[str, ...], str | None, str | None, str | None]:
    return tuple(sorted(entry.names())), entry.version, entry.resolved, entry.integrity


def _check_entry(key: str, entry: YarnEntry) -> list[Finding]:
    found: list[Finding] = []
    names = entry.names()
    aliases = [s for s in entry.specifiers if split_specifier(s)[1].startswith("npm:")]
    if len(names) != 1 or aliases:
        detail = f"installs one package under another's name: {', '.join(sorted(aliases or entry.specifiers))[:200]}"
        found.append(Finding(Reason.NON_REGISTRY_RESOLVED, key, detail))
    name = sorted(names)[0]
    resolved, version = entry.resolved, entry.version
    m = _RESOLVED.fullmatch(resolved) if isinstance(resolved, str) else None
    if m is None:
        found.append(Finding(Reason.NON_REGISTRY_RESOLVED, key, f"resolved is {resolved!r}, not the npm registry"))
    elif ".." in m["path"] or "%" in m["path"] or m["path"] != f"{name}/-/{name.rsplit('/', 1)[-1]}-{version}.tgz":
        # The registry's own form only. `%2e%2e` is `..` to a URL parser; another tarball name is another package.
        detail = f"resolved is {resolved!r}, not the registry tarball of {name}@{version}"
        found.append(Finding(Reason.NON_REGISTRY_RESOLVED, key, detail))
    if not entry.integrity or not entry.integrity.strip():
        found.append(Finding(Reason.MISSING_INTEGRITY, key, "no integrity hash: the tarball is not pinned"))
    return found


def _parse(data: bytes, side: str, findings: list[Finding]) -> dict[str, YarnEntry] | None:
    try:
        return parse(data)
    except YarnLockError as exc:
        findings.append(Finding(Reason.LOCKFILE_MALFORMED, LOCKFILE, f"{side} {LOCKFILE}: {exc}"))
        return None


def versions(entries: dict[str, YarnEntry]) -> dict[str, str]:
    """specifier -> resolved version, for every specifier of every entry that has a version."""
    return {spec: e.version for e in entries.values() if e.version for spec in e.specifiers}
