"""The Python preflight and patch gates, composed once (the npm ones are workflows.checkout_steps.preflight_step and
security.gates.evaluate, which hand Python trees to these).

Preflight (base and head checkouts): the layout (a refusal ends the run with its reason), the lockfile or
requirements diff, the pytest-config and Python-config check, and the bumped packages. A head whose layout differs
from the base (uv.lock added, requirements moved) is a layout change a human must look at.

Gates (the agent's patch): Python patch integrity, then the shared risk rules (size, sensitive major bump, what the
proposal cannot show, hidden characters), then the model's refused edits. The JS partial-migration and scope checks
read JS imports only and have no Python twin yet.
"""

from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from ddra.ecosystems import dispatch
from ddra.ecosystems.python import requirements as reqs
from ddra.ecosystems.python.layout import Layout, Refusal
from ddra.security import attempts, py_integrity, pytest_config, python_bumps, python_lock
from ddra.security.reasons import Finding, Reason
from ddra.security.risk_rules import Bump, decide


def _read(path: Path) -> bytes:
    return path.read_bytes() if path.is_file() else b""


def preflight(base: Path, head: Path, base_layout: Layout | Refusal | None) -> tuple[list[Finding], list[Bump]]:
    """Findings (any one sends the run to a human) and the bumped packages, for a base whose layout is Python."""
    if isinstance(base_layout, Refusal) or base_layout is None:
        code, detail = (base_layout.code, base_layout.detail) if base_layout else (Reason.NO_PYTHON_LOCKFILE, "")
        return [Finding(code, "", detail)], []
    head_layout = dispatch.classify_dir(head)
    if isinstance(head_layout, Refusal):  # e.g. the PR adds a non-PyPI source or an option to a requirements file
        return [Finding(head_layout.code, "", f"head: {head_layout.detail}")], []
    if head_layout != base_layout:
        detail = f"base is {base_layout}, head is {head_layout}"
        return [Finding(Reason.LOCKFILE_UNSUPPORTED, "", f"the project layout changed in the PR: {detail}")], []
    findings = pytest_config.check(base, head)
    if base_layout.kind == "uv":
        findings += python_lock.check_uv_lock(_read(base / "uv.lock"), _read(head / "uv.lock"))
        bumps = python_bumps.from_uv_lock(_read(base / "uv.lock"), _read(head / "uv.lock"))
    else:
        pairs = [(_read(base / n), _read(head / n)) for n in base_layout.requirement_files]
        for name, (old, new) in zip(base_layout.requirement_files, pairs, strict=True):
            findings += python_lock.check_requirements(name, old.decode(errors="replace"), new.decode(errors="replace"))
        bumps = python_bumps.from_requirements(pairs)
    return findings, bumps


def _pinned_names(repo_dir: Path) -> set[str]:
    names = set(python_bumps.lock_versions(_read(repo_dir / "uv.lock")))
    for path in repo_dir.glob("*.txt"):
        names |= set(reqs.pins(_read(path).decode("utf-8", errors="replace")))
    return {py_integrity.module_name(n) for n in names}


def preflight_result(
    layout: Layout | Refusal, findings: list[Finding], bumps: list[Bump], advisory: list[Any]
) -> dict[str, Any]:
    """preflight_step's recorded output. `ecosystem` tells the workflow which test command and prompt to use."""
    return {
        "findings": [str(f.code) for f in findings],
        "advisory": advisory,
        "bumps": [[b.package, b.from_version, b.to_version] for b in bumps],
        "ecosystem": layout.kind if isinstance(layout, Layout) else "python",
    }


def evaluate(
    *,
    repo_dir: Path,
    base_tree: Mapping[str, bytes],
    patch: Mapping[str, bytes],
    bumps: Sequence[Bump],
    refused_edits: Iterable[str] = (),
    site_packages: Path | None = None,
) -> list[Finding]:
    """`site_packages`: the install snapshot, for the names a new module must not shadow; without it, the names
    of every package the lock or requirements pin (the import name a distribution most likely installs)."""
    skip = {".git", ".venv", "venv", "node_modules", "site-packages"}
    rels = (p.relative_to(repo_dir) for p in repo_dir.rglob("*.py"))
    files = [r.as_posix() for r in rels if not skip & set(r.parts)][:20_000]
    modules = py_integrity.project_modules(files)
    installed = py_integrity.installed_names(site_packages) | _pinned_names(repo_dir)
    findings = py_integrity.check(
        base_tree,
        patch,
        bumped=[b.package for b in bumps],
        modules=modules,
        installed=installed,
        is_dir=lambda rel: (repo_dir / rel).is_dir(),
    )
    risk = decide(findings, base_tree, patch, bumps)
    return [*risk.reasons, *attempts.findings_for_attempts(list(refused_edits))]
