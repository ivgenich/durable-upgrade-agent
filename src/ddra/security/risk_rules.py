"""The risk engine: four hard rules, each with a reason code. No score.

A 0-100 score invites tuning without evidence; hard rules are testable (docs/DECISIONS.md, "Risk engine").
  (i)   any finding from patch integrity (including `egress_added`), the lockfile diff or the scripts check
        -> needs_human;
  (ii)  a patch larger than MAX_FILES files or MAX_CHANGED_LINES changed lines -> needs_human (`patch_too_large`):
        upgrade repairs are small (spike C: 1-2 files), and a big patch is too much for a reviewer to trust;
  (iii) a major bump of a package in SENSITIVE_PACKAGES -> needs_human (`sensitive_package_major`): auth, crypto
        and HTTP code can pass the tests while changing security behaviour (defaults, verification, redirects);
  (iv)  a patch the proposal comment cannot show in full -> needs_human (`diff_truncated`, `long_line`,
        `patch_bytes_too_large`, `hidden_chars_added`; see security.diff_limits): nobody can approve bytes they
        were not shown.
Everything else is `ok`. `ok` never means "merge": a human still reviews the PR.
"""

import difflib
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum

from ddra.security import diff_limits, lockfile_diff, patch_integrity, scripts_check
from ddra.security.reasons import Finding, Reason

MAX_FILES = 10
MAX_CHANGED_LINES = 400
SENSITIVE_PACKAGES = frozenset(
    {
        # auth and sessions
        "jsonwebtoken", "jose", "passport", "passport-jwt", "passport-local", "express-session", "cookie-session",
        # crypto
        "bcrypt", "bcryptjs", "crypto-js", "node-forge", "argon2",
        # HTTP clients
        "axios", "node-fetch", "got", "undici", "superagent", "request",
        # HTTP servers and their security middleware
        "express", "helmet", "cors", "csurf", "cookie-parser",
    }
)  # fmt: skip
_VERSION = re.compile(r"^[\^~=v\s]*(\d+)(?:\.(\d+))?")


class Verdict(StrEnum):
    OK = "ok"
    NEEDS_HUMAN = "needs_human"


@dataclass(frozen=True)
class Bump:
    """One dependency the PR upgrades (a grouped PR has several)."""

    package: str
    from_version: str
    to_version: str


@dataclass(frozen=True)
class Decision:
    verdict: Verdict
    reasons: tuple[Finding, ...]


@dataclass(frozen=True)
class GateInput:
    """Everything the gates read. Lock and package.json bytes are the bump PR's base and head versions."""

    base_tree: Mapping[str, bytes]
    patch: Mapping[str, bytes]
    base_lock: bytes
    head_lock: bytes
    base_pkg: bytes
    head_pkg: bytes
    bumps: Sequence[Bump]


def assess(inp: GateInput) -> Decision:
    """Run the three checks, then apply the four rules."""
    findings = [
        *patch_integrity.check(dict(inp.base_tree), dict(inp.patch)),
        *lockfile_diff.check(inp.base_lock, inp.head_lock),
        *scripts_check.check(inp.base_pkg, inp.head_pkg),
    ]
    return decide(findings, inp.base_tree, inp.patch, inp.bumps)


def decide(
    findings: Iterable[Finding], base_tree: Mapping[str, bytes], patch: Mapping[str, bytes], bumps: Sequence[Bump]
) -> Decision:
    reasons = list(findings)  # rule (i)
    lines = sum(changed_lines(base_tree.get(p, b""), new) for p, new in patch.items())
    if len(patch) > MAX_FILES or lines > MAX_CHANGED_LINES:  # rule (ii)
        detail = f"{len(patch)} files, {lines} changed lines (limits {MAX_FILES} files, {MAX_CHANGED_LINES} lines)"
        reasons.append(Finding(Reason.PATCH_TOO_LARGE, "", detail))
    for bump in bumps:  # rule (iii)
        if bump.package.casefold() in SENSITIVE_PACKAGES and is_major(bump.from_version, bump.to_version):
            detail = f"{bump.package} {bump.from_version} -> {bump.to_version} is a major bump of a sensitive package"
            reasons.append(Finding(Reason.SENSITIVE_PACKAGE_MAJOR, bump.package, detail))
    reasons.extend(diff_limits.check(base_tree, patch))  # rule (iv)
    return Decision(Verdict.NEEDS_HUMAN if reasons else Verdict.OK, tuple(reasons))


def changed_lines(old: bytes, new: bytes) -> int:
    """Lines added plus lines removed, as a unified diff would count them."""
    a, b = old.splitlines(), new.splitlines()
    ops = difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes()
    return sum((i2 - i1) + (j2 - j1) for tag, i1, i2, j1, j2 in ops if tag != "equal")


def is_major(from_version: str, to_version: str) -> bool:
    """Semver-breaking: the major differs, or both are 0.x and the minor differs. Unparseable counts as major."""
    old, new = _VERSION.match(from_version), _VERSION.match(to_version)
    if old is None or new is None:
        return True
    if old[1] != new[1]:
        return True
    return old[1] == "0" and (old[2] or "0") != (new[2] or "0")
