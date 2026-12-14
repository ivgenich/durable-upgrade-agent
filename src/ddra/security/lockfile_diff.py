"""Lockfile preflight: what new code does the bump PR ask us to install?

`npm ci` installs exactly what package-lock.json says. A lockfile can point a package at any URL (a git repo, a
tarball on an attacker's host) and npm will fetch it, and `hasInstallScript` marks packages that want to run code
at install time. We install with `--ignore-scripts` on a network-limited sandbox, but a human should still know.
Only entries that are new or changed in the head lockfile are checked: the base is what the repo already trusts.
"""

import json
import re
from pathlib import Path
from typing import Any

from ddra.security.reasons import Finding, Reason

REGISTRY_PREFIX = "https://registry.npmjs.org/"
LOCKFILE = "package-lock.json"
# npm installs from npm-shrinkwrap.json when it exists, ignoring package-lock.json: the gate would read one file
# while `npm ci` installs from the other.
SHRINKWRAP = "npm-shrinkwrap.json"
_TARBALL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]*\.tgz")  # the file part of a registry tarball URL


def check(base_lock: bytes, head_lock: bytes) -> list[Finding]:
    """Findings for new or changed `packages` entries. Never raises: bad input is itself a finding."""
    findings: list[Finding] = []
    base_pkgs = _packages(base_lock, "base", findings)
    head_pkgs = _packages(head_lock, "head", findings)
    if base_pkgs is None or head_pkgs is None:
        return findings
    for key, entry in sorted(head_pkgs.items()):
        if key == "" or base_pkgs.get(key) == entry:
            continue  # the root project, or an entry the base already had
        if not isinstance(entry, dict):
            findings.append(Finding(Reason.LOCKFILE_MALFORMED, key, "package entry is not an object"))
            continue
        findings.extend(_check_entry(key, entry, _entry_name(base_pkgs.get(key))))
    return findings


def _check_entry(key: str, entry: dict[str, Any], base_name: str | None) -> list[Finding]:
    found: list[Finding] = []
    if entry.get("hasInstallScript") is True:
        found.append(Finding(Reason.INSTALL_SCRIPT, key, "package declares install scripts"))
    if entry.get("inBundle") is True:
        return found  # bundled deps ship inside their parent's tarball: no resolved/integrity of their own
    resolved = entry.get("resolved")
    if entry.get("link") is True:
        found.append(Finding(Reason.NON_REGISTRY_RESOLVED, key, f"new or changed link to local path {resolved!r}"))
        return found
    folder = key.rsplit("node_modules/", 1)[-1]
    name = entry.get("name")
    installs = name if isinstance(name, str) and name else folder
    if installs != folder and installs != base_name:
        # A new alias ("x": "npm:real@1") installs one package under another's name. Legitimate, but rare in a
        # bump and exactly how a lock entry smuggles another tarball in, so it goes to a human. A bump of an alias
        # the base already had (same name) is checked like any entry.
        found.append(Finding(Reason.NON_REGISTRY_RESOLVED, key, f"new alias: installs {installs!r} as {folder!r}"))
    if not isinstance(resolved, str) or not resolved.startswith(REGISTRY_PREFIX):
        found.append(Finding(Reason.NON_REGISTRY_RESOLVED, key, f"resolved is {resolved!r}, not the npm registry"))
    elif ".." in resolved or not _TARBALL.fullmatch(resolved.removeprefix(f"{REGISTRY_PREFIX}{installs}/-/")):
        # npm's own form only: <registry>/<name>/-/<file>.tgz. No `..`, no percent escapes (%2e%2e is `..` to a
        # URL parser), no query or fragment, and the tarball of the package the entry installs.
        detail = f"resolved is {resolved!r}, not the registry tarball of {installs!r}"
        found.append(Finding(Reason.NON_REGISTRY_RESOLVED, key, detail))
    integrity = entry.get("integrity")
    if not isinstance(integrity, str) or not integrity.strip():
        found.append(Finding(Reason.MISSING_INTEGRITY, key, "no integrity hash: the tarball is not pinned"))
    return found


def _entry_name(entry: object) -> str | None:
    """The `name` of a base lock entry, if it has one (an alias the base already trusts)."""
    name = entry.get("name") if isinstance(entry, dict) else None
    return name if isinstance(name, str) else None


def check_variants(head_dir: Path) -> list[Finding]:
    """A head that npm would install from another lockfile than the one this gate reads."""
    if (head_dir / SHRINKWRAP).is_file():
        detail = f"{SHRINKWRAP} present: npm installs from it, the preflight reads {LOCKFILE}"
        return [Finding(Reason.LOCKFILE_UNSUPPORTED, SHRINKWRAP, detail)]
    return []


def _packages(data: bytes, side: str, findings: list[Finding]) -> dict[str, Any] | None:
    """The `packages` map, or None after recording why it cannot be read."""
    try:
        doc = json.loads(data)
    except (ValueError, UnicodeDecodeError) as exc:
        findings.append(Finding(Reason.LOCKFILE_MALFORMED, LOCKFILE, f"{side} lockfile is not valid JSON: {exc}"))
        return None
    if not isinstance(doc, dict):
        findings.append(Finding(Reason.LOCKFILE_MALFORMED, LOCKFILE, f"{side} lockfile is not a JSON object"))
        return None
    packages = doc.get("packages")
    if not isinstance(packages, dict):
        version = doc.get("lockfileVersion")
        findings.append(
            Finding(Reason.LOCKFILE_UNSUPPORTED, LOCKFILE, f"{side} lockfileVersion {version!r} has no packages map")
        )
        return None
    return packages
