"""The patch gates, composed once. The service (workflows.verify_steps.gates_step) and the synthetic and real
benchmarks (bench.run) call `evaluate`; the injection harness (bench.injection.gates) calls the same pieces one by
one so it can switch each off, and tests/unit/test_gate_composition.py checks that its production set adds up to
`evaluate`.

Order of the findings: patch integrity, then the manifest checks when given (lockfile, package.json), then the risk
rules, then the partial-migration scope check, then the model's refused edits.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from ddra.ecosystems import dispatch
from ddra.ecosystems.python import checks as python_checks
from ddra.security import attempts, importers, lockfiles, patch_integrity, scripts_check
from ddra.security.lockfile_kind import Detected
from ddra.security.reasons import Finding
from ddra.security.risk_rules import Bump, decide


@dataclass(frozen=True)
class Manifests:
    """The bump PR's base and head lockfile and package.json bytes (the service has them; benchmarks do not)."""

    base_lock: bytes
    head_lock: bytes
    base_pkg: bytes
    head_pkg: bytes
    lock: Detected = field(default_factory=lambda: Detected("npm"))  # which lockfile base_lock/head_lock are


def evaluate(
    *,
    repo_dir: Path,
    base_tree: Mapping[str, bytes],
    patch: Mapping[str, bytes],
    bumps: Sequence[Bump],
    refused_edits: Iterable[str] = (),
    manifests: Manifests | None = None,
    site_packages: Path | None = None,
) -> list[Finding]:
    """`site_packages`: a Python install snapshot (names a new module must not shadow); unused for npm."""
    if dispatch.ecosystem_of_dir(repo_dir) in dispatch.PYTHON:  # uv / pip: the pytest gates (ecosystems.python)
        return python_checks.evaluate(
            repo_dir=repo_dir,
            base_tree=base_tree,
            patch=patch,
            bumps=bumps,
            refused_edits=refused_edits,
            site_packages=site_packages,
        )
    findings = list(patch_integrity.check(dict(base_tree), dict(patch)))
    if manifests is not None:
        findings += lockfiles.diff(manifests.lock, manifests.base_lock, manifests.head_lock)
        findings += scripts_check.check(manifests.base_pkg, manifests.head_pkg)
    risk = decide(findings, base_tree, patch, bumps)
    return [
        *risk.reasons,
        *importers.check(repo_dir, set(patch), [b.package for b in bumps], contents=patch, base=base_tree),
        *attempts.findings_for_attempts(list(refused_edits)),
    ]
