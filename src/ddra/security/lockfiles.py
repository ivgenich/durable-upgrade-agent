"""The lockfile preflight for either supported installer: which lockfile, its findings, and the bumps it shows.

npm reads package-lock.json (lockfile_diff, bumps); yarn v1 reads yarn.lock (yarn_lock, yarn_bumps). Anything
lockfile_kind calls unsupported, and a PR that changes which installer the project uses, is one
`lockfile_unsupported` finding: the install would read a lockfile no gate has checked. declared_deps then checks
that every package.json range (the root's and each workspace's) installs from the registry through the lockfile.
"""

from dataclasses import dataclass, field
from pathlib import Path

from ddra.security import declared_deps, lockfile_diff, yarn_lock
from ddra.security.bumps import bumps_from_lockfiles
from ddra.security.lockfile_kind import PACKAGE_LOCK, Detected, Kind, detect_dir
from ddra.security.reasons import Finding, Reason
from ddra.security.risk_rules import Bump
from ddra.security.scripts_check import MAX_WORKSPACE_MANIFESTS, PACKAGE_JSON
from ddra.security.yarn_bumps import bumps_from_yarn


@dataclass(frozen=True)
class Preflight:
    kind: Kind | None
    findings: list[Finding] = field(default_factory=list)
    bumps: list[Bump] = field(default_factory=list)


def _read(path: Path) -> bytes:
    return path.read_bytes() if path.is_file() else b""


def _manifest_pairs(base: Path, head: Path) -> list[tuple[bytes, bytes]]:
    """(base, head) bytes of the root package.json, then of each nested one outside node_modules (yarn workspaces),
    as many as scripts_check reads."""
    nested = sorted(p for p in head.rglob(PACKAGE_JSON) if "node_modules" not in p.relative_to(head).parts)
    rels = [p.relative_to(head) for p in nested if p.parent != head][:MAX_WORKSPACE_MANIFESTS]
    return [(_read(base / rel), _read(head / rel)) for rel in [Path(PACKAGE_JSON), *rels]]


def diff(detected: Detected, base_lock: bytes, head_lock: bytes) -> list[Finding]:
    """The new-or-changed-entry rules for the lockfile `detected` names."""
    if detected.kind == "yarn":
        return yarn_lock.check(base_lock, head_lock)
    return lockfile_diff.check(base_lock, head_lock)


def installs_nothing(kind: Kind | None, has_package_lock: bool) -> bool:
    """No lockfile the install reads: none at all, or npm with only npm-shrinkwrap.json (`no_npm_lockfile`)."""
    return kind == "none" or (kind == "npm" and not has_package_lock)


def preflight(base: Path, head: Path) -> Preflight:
    head_kind, base_kind = detect_dir(head), detect_dir(base)
    if head_kind.kind is None:
        return Preflight(None, [Finding(Reason.LOCKFILE_UNSUPPORTED, "", head_kind.detail)])
    if base_kind.kind not in (head_kind.kind, "none"):
        detail = f"the PR changes the installer: base {base_kind.kind or base_kind.detail}, head {head_kind.kind}"
        return Preflight(None, [Finding(Reason.LOCKFILE_UNSUPPORTED, "", detail)])
    if installs_nothing(head_kind.kind, (head / PACKAGE_LOCK).is_file()):
        return Preflight("none")
    name = head_kind.lockfile
    base_lock, head_lock = _read(base / name), _read(head / name)
    findings = diff(head_kind, base_lock, head_lock)
    if head_kind.kind == "yarn":
        bumps = bumps_from_yarn(base_lock, head_lock, _manifest_pairs(base, head))
        try:
            entries: dict[str, yarn_lock.YarnEntry] | None = yarn_lock.parse(head_lock)
        except yarn_lock.YarnLockError:
            entries = None  # already a lockfile_malformed finding; the range-kind rule still runs
        findings += declared_deps.check(head, entries, base)
    else:
        findings += declared_deps.check(head, None, base)
        findings += lockfile_diff.check_variants(head)
        bumps = bumps_from_lockfiles(base_lock, head_lock)
    return Preflight(head_kind.kind, findings, bumps)
