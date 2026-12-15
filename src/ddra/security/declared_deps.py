"""Every dependency the package.json files declare must come from the registry, through the lockfile.

`yarn install --frozen-lockfile` pins only the root package.json: a range declared only in a workspace package is
resolved live, and a `git` dependency runs its `prepare` script even under --ignore-scripts; `link:` makes symlinks
anywhere. So the preflight sends the PR to a human when:

- a range in ANY package.json of the tree (outside node_modules and .git; workspace or not) is not a registry range:
  `link:`, `file:`, `portal:`, `git...`, `github:`, a `user/repo` shorthand, `http(s):`, a path, or a tarball (all
  dependency fields, `peerDependencies` and `resolutions`); or
- (yarn) a `dependencies`, `devDependencies` or `optionalDependencies` range in the root or a workspace manifest is
  not a key of yarn.lock, unless it names a workspace package whose own version satisfies it (yarn links that one
  instead of fetching it). Workspaces are the folders the root's `workspaces` globs match the way yarn's node-glob
  does (`**` is zero or more folders; wildcards never match a dot folder; the root is never one); a glob form this
  module cannot match that way is `workspace_scan_incomplete`.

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


def all_manifests(root: Path) -> tuple[list[Path], list[Finding]]:
    """Every package.json in the tree outside node_modules and .git, sorted, as scripts_check walks them: the
    range-kind rule reads all of them, whether or not a workspace glob matches (a glob yarn reads differently from
    us must not hide a manifest)."""
    found = sorted(
        p for p in root.rglob(PACKAGE_JSON) if not {"node_modules", ".git"} & set(p.relative_to(root).parts[:-1])
    )
    if len(found) > MAX_WORKSPACE_MANIFESTS + 1:
        detail = f"{len(found)} {PACKAGE_JSON} files; only {MAX_WORKSPACE_MANIFESTS + 1} are checked"
        return found[: MAX_WORKSPACE_MANIFESTS + 1], [Finding(Reason.WORKSPACE_SCAN_INCOMPLETE, PACKAGE_JSON, detail)]
    return found, []


def workspace_manifests(root: Path) -> tuple[list[Path], list[Finding]]:
    """The root package.json and the workspace packages yarn links: the folders its `workspaces` globs match
    (node-glob semantics: `**` is zero or more folders; no `*` or `**` matches a dot folder; never the root)."""
    doc = _load(root / PACKAGE_JSON) or {}
    spec = doc.get("workspaces")
    patterns = spec.get("packages") if isinstance(spec, dict) else spec
    if patterns is None:
        return [root / PACKAGE_JSON], []
    if not isinstance(patterns, list) or not all(isinstance(p, str) and _plain(p) for p in patterns):
        detail = f"workspaces {str(patterns)[:200]} is not a list of plain globs"
        return [root / PACKAGE_JSON], [Finding(Reason.WORKSPACE_SCAN_INCOMPLETE, PACKAGE_JSON, detail)]
    manifests, findings = all_manifests(root)
    found = [m for m in manifests if m.parent != root and any(glob_match(m.parent.relative_to(root).as_posix(), p)
                                                              for p in patterns)]  # fmt: skip
    return [root / PACKAGE_JSON, *found], findings


def _segments(pattern: str) -> list[str]:
    return [s for s in pattern.strip("/").removeprefix("./").split("/") if s not in ("", ".")]


def _plain(pattern: str) -> bool:
    """A glob this module matches the way node-glob does: `*` and `**` only, no `..`, no `**` inside a segment."""
    segments = _segments(pattern)
    return (
        bool(_PATTERN.fullmatch(pattern) and segments)
        and ".." not in segments
        and all(s == "**" or "**" not in s for s in segments)
    )


def glob_match(rel: str, pattern: str) -> bool:
    """Does folder `rel` (posix, relative to the root, never "") match workspace glob `pattern`?"""
    return _match(rel.split("/"), _segments(pattern))


def _match(parts: list[str], pats: list[str]) -> bool:
    if not pats:
        return not parts
    head, rest = pats[0], pats[1:]
    if head == "**":  # zero or more folders, none of them a dot folder
        return _match(parts, rest) or (bool(parts) and not parts[0].startswith(".") and _match(parts[1:], pats))
    if not parts:
        return False
    part = parts[0]
    if part.startswith(".") and not head.startswith("."):  # node-glob: a wildcard never matches a leading dot
        return False
    return fnmatch.fnmatchcase(part, head) and _match(parts[1:], rest)


def check(root: Path, yarn_entries: dict[str, YarnEntry] | None, base: Path | None = None) -> list[Finding]:
    """Findings for the tree at `root`. `yarn_entries`: the parsed yarn.lock, or None for npm. `base`: the trusted
    base tree; a range in a manifest that is neither the root nor a workspace and that the base's manifest at the
    same path already declares is not the PR's doing (an `examples/` package with `file:..`) and is not flagged."""
    everything, findings = all_manifests(root)
    workspaces, ws_findings = workspace_manifests(root)
    findings += [f for f in ws_findings if f not in findings]
    docs = {m: _load(m) for m in everything}
    keys = {s for e in (yarn_entries or {}).values() for s in e.specifiers}
    linked = {d["name"]: d.get("version") for m in workspaces[1:] if (d := docs.get(m) or _load(m))
              and isinstance(d.get("name"), str)}  # fmt: skip
    for manifest, doc in docs.items():
        rel = manifest.relative_to(root).as_posix()
        if doc is None:
            findings.append(Finding(Reason.PACKAGE_JSON_MALFORMED, rel, "not a JSON object"))
            continue
        locked_rule = yarn_entries is not None and manifest in workspaces
        trusted = (_load(base / rel) or {}) if base is not None and manifest not in workspaces else {}
        for field in (*ALL_FIELDS, "resolutions"):
            deps = doc.get(field) or {}
            if not isinstance(deps, dict):
                findings.append(Finding(Reason.PACKAGE_JSON_MALFORMED, rel, f"{field} is not an object"))
                continue
            known = trusted.get(field)
            known = known if isinstance(known, dict) else {}
            for name, spec in sorted(deps.items()):
                if not (isinstance(spec, str) and known.get(name) == spec):
                    findings += _check_one(rel, field, name, spec, locked_rule, keys, linked)
    return findings


def _check_one(
    rel: str, field: str, name: str, spec: object, locked_rule: bool, keys: set[str], linked: dict[str, object]
) -> list[Finding]:
    if not isinstance(spec, str):
        return [Finding(Reason.PACKAGE_JSON_MALFORMED, rel, f"{field}.{name} is not a string")]
    if why := special_range(spec):
        return [Finding(Reason.NON_REGISTRY_DEPENDENCY, rel, f"{field}.{name} {spec[:120]!r}: {why}")]
    if not locked_rule or field not in LOCKED_FIELDS or f"{name}@{spec}" in keys:
        return []
    version = linked.get(name)
    if isinstance(version, str) and satisfies(version, spec):
        return []  # a workspace package: yarn links it
    detail = f"{field}.{name} {spec[:120]!r} has no yarn.lock entry: yarn would resolve it at install time"
    return [Finding(Reason.DEPENDENCY_NOT_LOCKED, rel, detail)]
