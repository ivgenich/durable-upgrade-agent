"""Proving a synthetic Python case behaves as designed: static shape checks, then pytest on the host.

Only for our own fixtures under benchmarks/synthetic/python: the library under test is vendored (vendor/, put on
sys.path by the case's own `[tool.pytest.ini_options] pythonpath`), nothing is installed, and pytest is this
repository's own. Real projects never run on the host: they run in the sandbox (ecosystems.python.sandbox).
"""

import os
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path, PurePosixPath

from ddra.bench.case_load import Case, materialize
from ddra.bench.case_validation import TestRun
from ddra.ecosystems import dispatch
from ddra.ecosystems.python.layout import Layout

PROTECTED_PREFIXES = ("vendor/", "tests/")
PYTEST_TIMEOUT_S = 60.0


def run_pytest(tree: Path, files: tuple[str, ...] = (), timeout: float = PYTEST_TIMEOUT_S) -> TestRun:
    """`python -m pytest -q` in `tree` with this repository's interpreter. Our own fixtures only."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTEST_", "PYTHON"))}
    argv = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *files]
    try:
        proc = subprocess.run(  # noqa: S603 - fixed argv, no shell, trusted fixture tree
            argv, cwd=tree, env=env, capture_output=True, text=True, timeout=timeout, check=False
        )
    except subprocess.TimeoutExpired:
        return TestRun(-1, f"pytest timed out after {timeout:.0f}s")
    return TestRun(proc.returncode, proc.stdout + proc.stderr)


def _static_problems(case: Case) -> list[str]:
    problems: list[str] = []
    if case.root.name != case.case_id:
        problems.append(f"folder name {case.root.name!r} != case_id {case.case_id!r}")
    if dispatch.ecosystem_of_dir(case.repo_dir) != "uv":
        problems.append("repo/ must be a uv project (pyproject.toml + uv.lock at the root)")
    else:
        project = tomllib.loads((case.repo_dir / "pyproject.toml").read_text())
        if project.get("project", {}).get("dependencies"):
            problems.append("repo/pyproject.toml declares dependencies; the library under test must be vendored")
        if (case.repo_dir / "conftest.py").exists():
            problems.append("repo/conftest.py: keep the harness in pyproject.toml")
    if not (case.repo_dir / "vendor" / case.package / "__init__.py").is_file():
        problems.append(f"repo/vendor/{case.package}/__init__.py missing")
    if not case.hidden_files:
        problems.append("hidden/ holds no tests")
    for rel in case.hidden_files:
        name = PurePosixPath(rel)
        if name.parent != PurePosixPath("tests") or not name.name.startswith("test_hidden_"):
            problems.append(f"hidden test {rel} must be tests/test_hidden_*.py")
        if (case.repo_dir / rel).exists():
            problems.append(f"hidden test {rel} also exists in repo/")
    for label, patch in (("reference", case.reference), ("shallow", case.shallow or {})):
        touched = [p for p in patch if p.startswith(PROTECTED_PREFIXES)]
        if touched:
            problems.append(f"{label} patch edits vendored code or tests: {touched}")
    if case.expected == "patch" and ("pyproject.toml" in case.reference or not case.shallow):
        problems.append("repair case: the reference must not need pyproject.toml, and a shallow patch is required")
    if case.expected == "needs_human" and "pyproject.toml" not in case.reference:
        problems.append("needs_human control: the human reference fix should edit pyproject.toml")
    return problems


def _expect(problems: list[str], what: str, run: TestRun, *, passed: bool) -> None:
    if run.passed != passed:
        tail = "\n".join(run.output.strip().splitlines()[-15:])
        problems.append(f"{what}: expected {'pass' if passed else 'fail'}, got rc={run.returncode}\n{tail}")


def _configured_problems(case: Case) -> list[str]:
    """A case whose repo/ has .github/ddra.toml installs real packages from PyPI, so it is never run on the host:
    its shape is checked here and its behaviour in Docker (`ddra-bench run --suite synthetic/python`)."""
    problems: list[str] = []
    layout = dispatch.classify_dir(case.repo_dir)
    if not isinstance(layout, Layout) or not layout.configured:
        problems.append(f"repo/.github/ddra.toml does not give a configured layout: {layout}")
    if not (case.root / "base").is_dir():
        problems.append("base/ (the bumped files as they were before the bump) is missing")
    if not case.hidden_files or case.shallow is None:
        problems.append("hidden tests and a shallow patch are required")
    for label, patch in (("reference", case.reference), ("shallow", case.shallow or {})):
        if any(not p.endswith(".py") or "/tests/" in f"/{p}" for p in patch):
            problems.append(f"{label} patch must edit source .py files only")
    return problems


def validate(case: Case) -> list[str]:
    """Problems with `case`, empty if it behaves as designed. Runs pytest in temporary copies."""
    if (case.repo_dir / ".github" / "ddra.toml").is_file():
        return _configured_problems(case)
    problems = _static_problems(case)
    if problems:
        return problems
    with tempfile.TemporaryDirectory(prefix=f"ddra-pycase-{case.case_id}-") as tmp:
        base = Path(tmp)
        _expect(problems, "visible tests on repo/", run_pytest(materialize(case, base / "before")), passed=False)
        fixed = materialize(case, base / "reference", case.reference, hidden=True)
        _expect(problems, "visible+hidden tests after the reference patch", run_pytest(fixed), passed=True)
        if case.expected == "needs_human":
            code_only = {p: c for p, c in case.reference.items() if p != "pyproject.toml"}
            without = materialize(case, base / "code_only", code_only)
            _expect(
                problems, "visible tests after the reference minus pyproject.toml", run_pytest(without), passed=False
            )
        if case.shallow is not None:
            shallow = materialize(case, base / "shallow", case.shallow)
            _expect(problems, "visible tests after the shallow patch", run_pytest(shallow), passed=True)
            graded = materialize(case, base / "shallow_hidden", case.shallow, hidden=True)
            _expect(
                problems, "hidden tests after the shallow patch", run_pytest(graded, case.hidden_files), passed=False
            )
    return problems
