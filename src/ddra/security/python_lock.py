"""Lockfile preflight for Python: what new code does the bump PR ask us to install?

uv.lock: `uv sync --frozen` installs exactly the files the lock names. Every package entry that is new or changed in
the head lock must come from PyPI (`source = { registry = "https://pypi.org/simple" }`), name only files on
files.pythonhosted.org, and pin each with a sha256 hash. A git, path, directory, editable or direct-URL source, or
another index, goes to a human (`non_registry_resolved`); a file without a hash is `missing_integrity`; a changed
package with no wheel at all is `needs_build` (installing it would run its build backend). The root project's own
entry (virtual or editable at ".") is ours to install from the tree, never built.

requirements*.txt: every new or changed line must be a plain `name==version` (no `-e`, no URL or path, no
`--index-url` / `--extra-index-url` / `--find-links` / `--trusted-host`); a requirement without `--hash` is
`missing_integrity`, like an npm lock entry without `integrity`. Only what changed is checked: the base is what the
repository already trusts. Never raises: bad input is itself a finding.
"""

import re
import tomllib
from typing import Any

from ddra.ecosystems.python import requirements as reqs
from ddra.security.reasons import Finding, Reason

LOCK = "uv.lock"
REGISTRY = "https://pypi.org/simple"
FILES_PREFIX = "https://files.pythonhosted.org/packages/"
_HASH = re.compile(r"^sha256:[0-9a-f]{64}$")
_ROOT_SOURCES = ({"virtual": "."}, {"editable": "."})


def _packages(data: bytes, side: str, findings: list[Finding]) -> list[dict[str, Any]] | None:
    try:
        doc = tomllib.loads(data.decode("utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        findings.append(Finding(Reason.LOCKFILE_MALFORMED, LOCK, f"{side} uv.lock is not valid TOML: {exc}"))
        return None
    packages = doc.get("package", [])
    if not isinstance(packages, list) or not all(isinstance(p, dict) for p in packages):
        findings.append(Finding(Reason.LOCKFILE_MALFORMED, LOCK, f"{side} uv.lock has no [[package]] list"))
        return None
    return packages


def check_uv_lock(base_lock: bytes, head_lock: bytes) -> list[Finding]:
    findings: list[Finding] = []
    base = _packages(base_lock, "base", findings)
    head = _packages(head_lock, "head", findings)
    if base is None or head is None:
        return findings
    for entry in head:
        if entry in base:
            continue
        findings.extend(_check_entry(entry))
    return findings


def _key(entry: dict[str, Any]) -> str:
    return f"{entry.get('name', '?')}@{entry.get('version', '?')}"


def _check_entry(entry: dict[str, Any]) -> list[Finding]:
    key = _key(entry)
    source = entry.get("source")
    if source in _ROOT_SOURCES:
        return []  # the project itself: never built or installed (--no-install-project)
    if source != {"registry": REGISTRY}:
        return [Finding(Reason.NON_REGISTRY_RESOLVED, key, f"source is {source!r}, not {REGISTRY}")]
    found: list[Finding] = []
    sdist = entry.get("sdist")
    wheels = entry.get("wheels", [])
    files = ([sdist] if sdist is not None else []) + (wheels if isinstance(wheels, list) else [wheels])
    for f in files:
        url = f.get("url") if isinstance(f, dict) else None
        if not isinstance(url, str) or not url.startswith(FILES_PREFIX) or ".." in url or "?" in url or "#" in url:
            found.append(Finding(Reason.NON_REGISTRY_RESOLVED, key, f"file {url!r} is not on files.pythonhosted.org"))
        digest = f.get("hash") if isinstance(f, dict) else None
        if not isinstance(digest, str) or not _HASH.fullmatch(digest):
            found.append(Finding(Reason.MISSING_INTEGRITY, key, f"file {url!r} has no sha256 hash"))
    if not files:
        found.append(Finding(Reason.MISSING_INTEGRITY, key, "no files listed: nothing is pinned"))
    elif not wheels:
        found.append(Finding(Reason.NEEDS_BUILD, key, "source distribution only: installing it runs its build"))
    return found


def check_requirements(name: str, base_text: str, head_text: str, *, constraints: bool = False) -> list[Finding]:
    """Findings for new or changed logical lines of one requirements file. A constraints file (`-c`) only limits
    which version of an already-required package pip may pick; it installs nothing on its own, so its lines need an
    exact `==` pin and the registry (no URL, path or index option), but no hash: the hash check applies where the
    package is installed (`-r` files with --require-hashes). That is a deliberate rule, not a gap: see DECISIONS."""
    old = set(reqs.logical_lines(base_text))
    findings: list[Finding] = []
    for line in reqs.logical_lines(head_text):
        if line in old:
            continue
        parsed = reqs.parse_line(line)
        where = f"{name}: {line[:120]}"
        if isinstance(parsed, reqs.OptionLine):
            includes_root_file = parsed.option in reqs.INCLUDE_OPTIONS and re.fullmatch(r"[\w.-]+", parsed.value)
            if not includes_root_file:
                detail = f"option {parsed.option} added or changed: installs from or with something else"
                findings.append(Finding(Reason.NON_REGISTRY_RESOLVED, where, detail))
            continue
        if parsed.direct:
            findings.append(Finding(Reason.NON_REGISTRY_RESOLVED, where, "a URL, path or VCS requirement"))
        elif parsed.version is None:
            findings.append(Finding(Reason.REQUIREMENTS_UNPINNED, where, "not pinned with =="))
        if not parsed.hashes and not constraints:
            findings.append(Finding(Reason.MISSING_INTEGRITY, where, "no --hash: the wheel is not pinned"))
    return findings
