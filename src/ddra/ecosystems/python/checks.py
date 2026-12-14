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
from ddra.ecosystems.python import pin_files, repo_config, sdists
from ddra.ecosystems.python import requirements as reqs
from ddra.ecosystems.python.layout import Layout, Refusal
from ddra.security import attempts, py_integrity, pytest_config, python_bumps, python_lock
from ddra.security.reasons import Finding, Reason
from ddra.security.risk_rules import Bump, decide


def _read(path: Path) -> bytes:
    return path.read_bytes() if path.is_file() else b""


def _config_changes(base: Path, head: Path, base_layout: Layout) -> list[Finding]:
    """The config file, the test command's files: the PR may change none of them (`repo_config_changed`)."""
    old, new = _read(base / repo_config.CONFIG_PATH), _read(head / repo_config.CONFIG_PATH)
    paths = [repo_config.CONFIG_PATH] if old != new else []
    if base_layout.configured and old == new:
        cfg = repo_config.parse(old, dispatch.dir_reader(base))
        paths += [p for p in cfg.script_paths(dispatch.dir_reader(base)) if _read(base / p) != _read(head / p)]
    detail = "how the tests are installed or run must be the same on both branches"
    return [Finding(Reason.REPO_CONFIG_CHANGED, p, detail) for p in paths]


def preflight(base: Path, head: Path, base_layout: Layout | Refusal | None) -> tuple[list[Finding], list[Bump]]:
    """Findings (any one sends the run to a human) and the bumped packages, for a base whose layout is Python."""
    if isinstance(base_layout, Refusal) or base_layout is None:
        code, detail = (base_layout.code, base_layout.detail) if base_layout else (Reason.NO_PYTHON_LOCKFILE, "")
        return [Finding(code, "", detail)], []
    if changed_config := _config_changes(base, head, base_layout):
        return changed_config, []
    head_layout = dispatch.classify_dir(head)
    if isinstance(head_layout, Refusal):  # e.g. the PR adds a non-PyPI source or an option to a requirements file
        return [Finding(head_layout.code, "", f"head: {head_layout.detail}")], []
    if lost := _hashes_lost(head, base_layout, head_layout):
        return lost, []
    if head_layout != base_layout:
        detail = f"base is {base_layout}, head is {head_layout}"
        return [Finding(Reason.LOCKFILE_UNSUPPORTED, "", f"the project layout changed in the PR: {detail}")], []
    findings = pytest_config.check(base, head)
    inputs = set(base_layout.install_inputs)
    changed = sorted({*pin_files.changed(base, head), *(f for f in inputs if _read(base / f) != _read(head / f))})
    for rel in changed:
        if rel not in inputs:
            detail = f"{rel} changed, but the tests install only {', '.join(sorted(inputs))}"
            findings.append(Finding(Reason.BUMP_OUTSIDE_TEST_ENV, rel, detail))
        if rel != "uv.lock":  # every bumped requirements line meets the same registry and hash rules
            old, new = _read(base / rel).decode(errors="replace"), _read(head / rel).decode(errors="replace")
            is_constraint = rel in base_layout.constraint_inputs or (
                rel not in inputs and repo_config.is_constraints_name(Path(rel).name)
            )
            # A constraint installs nothing only under hash mode (--require-hashes --no-deps); in a project
            # without hashes it picks a transitive version that is installed unchecked, so it needs a hash too.
            free = is_constraint and base_layout.hash_mode
            findings += python_lock.check_requirements(rel, old, new, constraints=free)
    if base_layout.kind == "uv":
        findings += python_lock.check_uv_lock(_read(base / "uv.lock"), _read(head / "uv.lock"))
        bumps = python_bumps.from_uv_lock(_read(base / "uv.lock"), _read(head / "uv.lock"))
    else:
        files = base_layout.install_inputs
        bumps = python_bumps.from_requirements([(_read(base / n), _read(head / n)) for n in files])
        if base_layout.hash_mode:  # --no-deps: a constraint on a package no requirement names installs nothing
            required = _required_names(head, base_layout)
            bumps = [b for b in bumps if b.package in required]
    return findings, bumps


def _required_names(root: Path, layout: Layout) -> set[str]:
    files = [f for f in layout.install_inputs if f not in layout.constraint_inputs]
    return {r.name for f in files for r in reqs.requirements(_read(root / f).decode(errors="replace"))}


def _hashes_lost(head: Path, base_layout: Layout, head_layout: Layout | None) -> list[Finding]:
    """Hash mode is per project: when any base requirement line has a --hash, every requirement line of every
    head install input (named or reached through -r) must have one, or the install would drop --require-hashes."""
    if not base_layout.hash_mode or head_layout is None or head_layout.hashed:
        return []
    files = [f for f in head_layout.install_inputs if f not in head_layout.constraint_inputs]
    lost = [f for f in files if any(not r.hashes for r in reqs.requirements(_read(head / f).decode(errors="replace")))]
    detail = "the project installs with hashes; this file now has a requirement line without --hash"
    return [Finding(Reason.MISSING_INTEGRITY, f, detail) for f in lost]


def _pinned_names(repo_dir: Path) -> set[str]:
    names = set(python_bumps.lock_versions(_read(repo_dir / "uv.lock")))
    for path in repo_dir.glob("*.txt"):
        names |= set(reqs.pins(_read(path).decode("utf-8", errors="replace")))
    return {py_integrity.module_name(n) for n in names}


def allowed_sdists(base: Path, head: Path, layout: Layout) -> list[list[object]]:
    """The sdists that may be built (unchanged from base, hashed), as recorded JSON rows."""
    inputs = (*layout.requirement_files, "uv.lock")
    pins = sdists.allowed(layout, {n: _read(base / n) for n in inputs}, {n: _read(head / n) for n in inputs})
    return [p.as_list() for p in pins]


def preflight_result(
    layout: Layout | Refusal,
    findings: list[Finding],
    bumps: list[Bump],
    advisory: list[Any],
    sdist_pins: list[list[object]] | None = None,
) -> dict[str, Any]:
    """preflight_step's recorded output. `ecosystem` tells the workflow which prompt to use, `test_cmd` which
    command runs the tests (the repo's own from .github/ddra.toml, else the default), `sdists` which source
    builds the install may do. `details` names the file of each finding (shown to the human)."""
    return {
        "findings": [str(f.code) for f in findings],
        "details": [f"{f.path}: {f.detail}"[:300] for f in findings],
        "advisory": advisory,
        "bumps": [[b.package, b.from_version, b.to_version] for b in bumps],
        "ecosystem": layout.kind if isinstance(layout, Layout) else "python",
        "test_cmd": dispatch.test_cmd(layout.kind if isinstance(layout, Layout) else "python", layout),
        "sdists": sdist_pins or [],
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
