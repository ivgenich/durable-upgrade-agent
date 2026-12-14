"""Every dependency the package.json files declare must come from the registry, through the lockfile.

`yarn install --frozen-lockfile` pins only the root package.json: a range declared only in a workspace package is
resolved live, and a `git` dependency runs its `prepare` script even under --ignore-scripts; `link:` makes symlinks
anywhere. So the preflight reads the root manifest and every workspace manifest (the root's `workspaces` globs)
and sends the PR to a human when:

- a range is not a registry range: `link:`, `file:`, `portal:`, `git...`, `github:`, a `user/repo` shorthand,
  `http(s):`, a path, or a tarball (all dependency fields, `peerDependencies` and `resolutions`); or
- (yarn) a `dependencies`, `devDependencies` or `optionalDependencies` range is not a key of yarn.lock, unless it
  names a workspace package whose own version satisfies it (yarn links that one instead of fetching it).

npm gets the first rule for the root and its workspaces; `npm ci` itself refuses a package.json, workspace ones
included, that does not match package-lock.json.
"""

import fnmatch
import json
import re
from pathlib import Path
from typing import Any

from ddra.security.reasons import Finding, Reason
from ddra.security.scripts_check import MAX_WORKSPACE_MANIFESTS, PACKAGE_JSON
from ddra.security.semver_range import satisfies
from ddra.security.yarn_lock import YarnEntry

LOCKED_FIELDS = ("dependencies", "devDependencies", "optionalDependencies")
ALL_FIELDS = (*LOCKED_FIELDS, "peerDependencies")
_SPECIAL = re.compile(r"(?:link|file|portal|git|git\+[a-z]+|github|gitlab|bitbucket|gist|https?|exec|patch):", re.I)
_PATTERN = re.compile(r"[A-Za-z0-9_@.*/-]+")


def special_range(spec: str) -> str | None:
    """Why `spec` is not a registry range, or None. `npm:` aliases are left to the lockfile rules."""
    s = spec.strip()
    if _SPECIAL.match(s):
        return f"{s.split(':', 1)[0]}: dependency"
    if s.startswith((".", "/", "~/")) or re.search(r"\.(?:tgz|tar|tar\.gz)$", s, re.I):
        return "path or tarball dependency"
    if not s.startswith("npm:") and "/" in s:
        return "GitHub shorthand (user/repo)"
    return None


def _load(path: Path) -> dict[str, Any] | None:
    try:
        doc = json.loads(path.read_bytes())
    except OSError, ValueError, UnicodeDecodeError:
        return None
    return doc if isinstance(doc, dict) else None


def workspace_manifests(root: Path) -> tuple[list[Path], list[Finding]]:
    """The root package.json and those its `workspaces` globs match (outside node_modules), sorted."""
    doc = _load(root / PACKAGE_JSON) or {}
    spec = doc.get("workspaces")
    patterns = spec.get("packages") if isinstance(spec, dict) else spec
    if patterns is None:
        return [root / PACKAGE_JSON], []
    findings: list[Finding] = []
    if not isinstance(patterns, list) or not all(isinstance(p, str) and _PATTERN.fullmatch(p) for p in patterns):
        detail = f"workspaces {str(patterns)[:200]} is not a list of plain globs"
        return [root / PACKAGE_JSON], [Finding(Reason.WORKSPACE_SCAN_INCOMPLETE, PACKAGE_JSON, detail)]
    found: set[Path] = set()
    candidates = (p for p in root.rglob(PACKAGE_JSON) if "node_modules" not in p.relative_to(root).parts)
    for manifest in candidates:
        rel = manifest.parent.relative_to(root).as_posix()
        if manifest.parent != root and any(_glob_match(rel, pat) for pat in patterns):
            found.add(manifest)
    if len(found) > MAX_WORKSPACE_MANIFESTS:
        detail = f"{len(found)} workspace {PACKAGE_JSON} files; only {MAX_WORKSPACE_MANIFESTS} are checked"
        findings.append(Finding(Reason.WORKSPACE_SCAN_INCOMPLETE, PACKAGE_JSON, detail))
    return [root / PACKAGE_JSON, *sorted(found)[:MAX_WORKSPACE_MANIFESTS]], findings


def _glob_match(rel: str, pattern: str) -> bool:
    pat = pattern.strip("/").removeprefix("./")
    if "**" in pat:
        return fnmatch.fnmatchcase(rel, pat.replace("**/", "*").replace("**", "*"))
    return rel.count("/") == pat.count("/") and fnmatch.fnmatchcase(rel, pat)


def check(root: Path, yarn_entries: dict[str, YarnEntry] | None) -> list[Finding]:
    """Findings for the tree at `root`. `yarn_entries`: the parsed yarn.lock, or None for npm."""
    manifests, findings = workspace_manifests(root)
    docs = {m: _load(m) for m in manifests}
    keys = {s for e in (yarn_entries or {}).values() for s in e.specifiers}
    local = {d["name"]: d.get("version") for d in docs.values() if d and isinstance(d.get("name"), str)}
    for manifest, doc in docs.items():
        rel = manifest.relative_to(root).as_posix()
        if doc is None:
            if manifest.is_file():
                findings.append(Finding(Reason.PACKAGE_JSON_MALFORMED, rel, "not a JSON object"))
            continue
        for field in (*ALL_FIELDS, "resolutions"):
            deps = doc.get(field) or {}
            if not isinstance(deps, dict):
                findings.append(Finding(Reason.PACKAGE_JSON_MALFORMED, rel, f"{field} is not an object"))
                continue
            for name, spec in sorted(deps.items()):
                findings += _check_one(rel, field, name, spec, yarn_entries is not None, keys, local)
    return findings


def _check_one(
    rel: str, field: str, name: str, spec: object, yarn: bool, keys: set[str], local: dict[str, object]
) -> list[Finding]:
    if not isinstance(spec, str):
        return [Finding(Reason.PACKAGE_JSON_MALFORMED, rel, f"{field}.{name} is not a string")]
    if why := special_range(spec):
        return [Finding(Reason.NON_REGISTRY_DEPENDENCY, rel, f"{field}.{name} {spec[:120]!r}: {why}")]
    if not yarn or field not in LOCKED_FIELDS or f"{name}@{spec}" in keys:
        return []
    version = local.get(name)
    if isinstance(version, str) and satisfies(version, spec):
        return []  # a workspace package: yarn links it
    detail = f"{field}.{name} {spec[:120]!r} has no yarn.lock entry: yarn would resolve it at install time"
    return [Finding(Reason.DEPENDENCY_NOT_LOCKED, rel, detail)]
