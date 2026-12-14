"""Which package a bot PR bumps, and from which version to which, from its title and its package.json diff."""

import re
from dataclasses import dataclass

# Dependabot: "Bump glob from 8.1.0 to 10.3.3", "build(deps): bump @types/node from 18.0.0 to 20.1.0 in /app"
_DEPENDABOT = re.compile(
    r"\bbump (?P<pkg>@?[A-Za-z0-9._/-]+) from v?(?P<old>[0-9][^ ]*) to v?(?P<new>[0-9][^ ]*)", re.I
)
# Renovate: "Update dependency chai to v5", "fix(deps): update dependency got to v14.4.1 [security]"
_RENOVATE = re.compile(r"\bupdate dependency (?P<pkg>@?[A-Za-z0-9._/-]+) to v?(?P<new>[0-9][^ ]*)", re.I)
_LINE = re.compile(r'^(?P<sign>[-+])\s*"(?P<pkg>@?[A-Za-z0-9._/-]+)"\s*:\s*"(?P<spec>[^"]+)"', re.M)
_SPEC = re.compile(r"^[\^~>=<v ]*(?P<v>[0-9][0-9A-Za-z.+-]*)$")


@dataclass(frozen=True, slots=True)
class Bump:
    package: str
    old_version: str
    new_version: str


def _version(spec: str) -> str:
    m = _SPEC.match(spec.strip())
    return m.group("v") if m else ""


def from_manifest_patch(pkg: str, patch: str) -> tuple[str, str]:
    """(old, new) version of `pkg` in a package.json unified diff, "" where not found."""
    old = new = ""
    for m in _LINE.finditer(patch):
        if m.group("pkg") != pkg:
            continue
        if m.group("sign") == "-" and not old:
            old = _version(m.group("spec"))
        elif m.group("sign") == "+" and not new:
            new = _version(m.group("spec"))
    return old, new


def parse(title: str, manifest_patch: str) -> Bump | None:
    """The bump, or None for a title that names no single package (grouped updates, lockfile maintenance)."""
    if m := _DEPENDABOT.search(title):
        return Bump(m.group("pkg"), m.group("old"), m.group("new"))
    if m := _RENOVATE.search(title):
        old, new = from_manifest_patch(m.group("pkg"), manifest_patch)
        return Bump(m.group("pkg"), old, new or m.group("new")) if old else None
    return None
