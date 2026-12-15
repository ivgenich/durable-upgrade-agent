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

The parser accepts only a strict subset of what yarn 1.22's own lockfile parser reads: lines end in \n or \r\n
and hold no other control character; every key and value is a well-formed quoted string or a bare word yarn's
tokenizer starts ([a-zA-Z/.-]); blank and comment lines come only between entries. Anything else is
lockfile_malformed in base and head, so yarn never reads a file we passed differently, or through its js-yaml
fallback.
"""

import json
import re
from dataclasses import dataclass

from ddra.security.reasons import Finding, Reason

LOCKFILE = "yarn.lock"
REGISTRY_HOSTS = ("registry.yarnpkg.com", "registry.npmjs.org")
_RESOLVED = re.compile(r"https://(?:registry\.yarnpkg\.com|registry\.npmjs\.org)/(?P<path>[^#?]+)(?:#[0-9a-f]{40})?")
# The strict subset of yarn's own lockfile grammar this parser accepts; anything else is malformed, so yarn never
# falls back to its js-yaml reader for a file we passed. A token is a well-formed double-quoted string or a bare
# word that starts the way yarn's tokenizer starts one ([a-zA-Z/.-]) and holds no space, comma, colon or quote.
_QUOTED = r'"(?:[^"\\\x00-\x1f]|\\.)*"'
_BARE = r'[a-zA-Z/.-][^\s,:"]*'
_TOKEN = rf"(?:{_QUOTED}|{_BARE})"
_HEADER = re.compile(rf"{_TOKEN}(?:, {_TOKEN})*:")
_FIELD = re.compile(rf"(?P<key>{_TOKEN})(?P<colon>:?) (?P<value>{_TOKEN})")
_DEP = re.compile(rf"(?P<key>{_TOKEN}) (?P<value>{_TOKEN})")
# Line breaks other than \n and \r\n (str.splitlines() splits on all of these), and every other control character.
_BAD_CHARS = re.compile("[\x00-\x08\x09\x0b-\x1f\x7f\x85\u2028\u2029\ufeff]")
_FIELD_KEYS = frozenset({"version", "resolved", "integrity", "uid"})
_MAP_KEYS = frozenset({"dependencies", "optionalDependencies"})
_INTEGRITY = re.compile(r"sha1-[A-Za-z0-9+/]{27}=|sha512-[A-Za-z0-9+/]{86}==")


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

    in_map = False  # inside a `dependencies:` block: indent-4 lines are its entries
    text = text.replace("\r\n", "\n")
    if "\r" in text or _BAD_CHARS.search(text):
        raise YarnLockError("a control character or a line break other than \\n or \\r\\n")
    for number, line in enumerate(text.split("\n"), 1):
        if not line or line.startswith("#"):
            close()  # a blank or comment line ends the entry: only another entry may follow
            specs = None
            continue
        indent = len(line) - len(line.lstrip(" "))
        if indent == 0:
            if _HEADER.fullmatch(line) is None:
                raise YarnLockError(f"line {number}: not an entry key line")
            close()
            specs = tuple(_unquote(t) for t in re.findall(_TOKEN, line[:-1]))
            fields = {}
            in_map = False
            if not all(specs):
                raise YarnLockError(f"line {number}: empty specifier")
        elif specs is None:
            raise YarnLockError(f"line {number}: indented line outside an entry (a blank line inside one?)")
        elif indent == 2:
            in_map = _field(line[2:], number, fields)
        elif indent != 4 or not in_map or (m := _DEP.fullmatch(line[4:])) is None:
            raise YarnLockError(f"line {number}: unexpected line")
        else:
            for token in (m["key"], m["value"]):  # well-formed; the ranges themselves are not checked
                _unquote(token)
    close()
    return entries


def _field(text: str, number: int, fields: dict[str, str]) -> bool:
    """Read one indent-2 line into `fields`; True when it opens a dependency map. yarn accepts `key value` and
    `key: value`, and the last of two equal keys wins, so anything but one plain `key value` line for a known key is
    refused: a second `resolved: ...` would otherwise be the URL yarn fetches while this parser saw the first."""
    if text.endswith(":"):
        if not re.fullmatch(_TOKEN, text[:-1]) or _unquote(text[:-1]) not in _MAP_KEYS:
            raise YarnLockError(f"line {number}: unknown block {text[:60]!r}")
        key, value = _unquote(text[:-1]), ""
    else:
        m = _FIELD.fullmatch(text)
        if m is None:
            raise YarnLockError(f"line {number}: unreadable field")
        if m["colon"]:
            raise YarnLockError(f"line {number}: `key: value` field (yarn reads it, so it could hide another value)")
        key, value = _unquote(m["key"]), _unquote(m["value"])
        if key not in _FIELD_KEYS:
            raise YarnLockError(f"line {number}: unknown field {key[:60]!r}")
    if key in fields:
        raise YarnLockError(f"line {number}: {key} given twice")
    fields[key] = value
    return key in _MAP_KEYS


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
    elif not all(_INTEGRITY.fullmatch(h) for h in entry.integrity.split()):
        detail = f"integrity {entry.integrity[:120]!r} is not sha1-/sha512- hashes in base64"
        found.append(Finding(Reason.MISSING_INTEGRITY, key, detail))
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
