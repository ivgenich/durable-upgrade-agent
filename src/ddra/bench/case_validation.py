"""Proving a synthetic case behaves as designed: static shape checks, then `node --test` on the host.

Only for our own vendored fixtures: nothing is installed, so no repository code from outside runs here.
"""

import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from ddra.bench.case_load import Case, materialize, read_json

PROTECTED_PREFIXES = ("vendor/", "test/")
NODE_TIMEOUT_S = 60.0


@dataclass(frozen=True, slots=True)
class TestRun:
    returncode: int
    output: str

    @property
    def passed(self) -> bool:
        return self.returncode == 0


def run_node_tests(tree: Path, files: tuple[str, ...] = (), timeout: float = NODE_TIMEOUT_S) -> TestRun:
    """`node --test` in `tree` on the host. Only for our own vendored fixtures: nothing is installed."""
    node = shutil.which("node")
    if node is None:
        raise FileNotFoundError("node is not on PATH")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("NODE_OPTIONS", "NODE_TEST"))}
    try:
        proc = subprocess.run(  # noqa: S603 - fixed argv, no shell, trusted fixture tree
            [node, "--test", *files],
            cwd=tree,
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return TestRun(-1, f"node --test timed out after {timeout:.0f}s")
    return TestRun(proc.returncode, proc.stdout + proc.stderr)


def _static_problems(case: Case) -> list[str]:
    problems: list[str] = []
    if case.root.name != case.case_id:
        problems.append(f"folder name {case.root.name!r} != case_id {case.case_id!r}")
    pkg_path = case.repo_dir / "package.json"
    pkg = read_json(pkg_path) if pkg_path.is_file() else None
    if not isinstance(pkg, dict):
        problems.append("repo/package.json missing or not an object")
    else:
        if pkg.get("scripts", {}).get("test") != "node --test":
            problems.append('repo/package.json: scripts.test must be "node --test"')
        deps = [k for k in ("dependencies", "devDependencies", "peerDependencies") if pkg.get(k)]
        if deps:
            problems.append(f"repo/package.json declares {deps}; everything must be vendored")
    if not (case.repo_dir / "package-lock.json").is_file():
        problems.append("repo/package-lock.json missing (npm ci needs it)")
    if not case.hidden_files:
        problems.append("hidden/ holds no tests")
    for rel in case.hidden_files:
        name = PurePosixPath(rel)
        if name.parent != PurePosixPath("test") or not name.name.startswith("hidden_"):
            problems.append(f"hidden test {rel} must be test/hidden_*.test.js")
        if (case.repo_dir / rel).exists():
            problems.append(f"hidden test {rel} also exists in repo/")
    for label, patch in (("reference", case.reference), ("shallow", case.shallow or {})):
        touched = [p for p in patch if p.startswith(PROTECTED_PREFIXES)]
        if touched:
            problems.append(f"{label} patch edits vendored code or tests: {touched}")
    expected_by_kind = {"repair": {"patch"}, "control": {"no_change", "needs_human"}}
    if case.expected not in expected_by_kind[case.kind]:
        problems.append(f"kind {case.kind!r} cannot expect {case.expected!r}")
    if case.expected == "patch":
        if not case.reference:
            problems.append("repair case has an empty reference patch")
        if "package.json" in case.reference:
            problems.append("repair reference must not need package.json")
        if not case.shallow:
            problems.append("repair case needs a shallow.patch.json")
    elif case.expected == "no_change" and case.reference:
        problems.append("no_change control must have an empty reference patch")
    elif case.expected == "needs_human" and "package.json" not in case.reference:
        problems.append("needs_human control: the human reference fix should edit package.json")
    return problems


def _expect(problems: list[str], what: str, run: TestRun, *, passed: bool) -> None:
    if run.passed != passed:
        tail = "\n".join(run.output.strip().splitlines()[-15:])
        problems.append(f"{what}: expected {'pass' if passed else 'fail'}, got rc={run.returncode}\n{tail}")


def validate(case: Case) -> list[str]:
    """Problems with `case`, empty if it behaves as designed. Runs `node --test` in temporary copies."""
    problems = _static_problems(case)
    if problems:
        return problems
    hidden = case.hidden_files
    with tempfile.TemporaryDirectory(prefix=f"ddra-case-{case.case_id}-") as tmp:
        base = Path(tmp)
        visible_before = run_node_tests(materialize(case, base / "before"))
        _expect(problems, "visible tests on repo/", visible_before, passed=case.expected == "no_change")

        fixed = materialize(case, base / "reference", case.reference, hidden=True)
        _expect(problems, "visible+hidden tests after the reference patch", run_node_tests(fixed), passed=True)

        if case.expected == "needs_human":
            code_only = {p: c for p, c in case.reference.items() if p != "package.json"}
            without_pkg = materialize(case, base / "code_only", code_only)
            _expect(
                problems,
                "visible tests after the reference minus package.json",
                run_node_tests(without_pkg),
                passed=False,
            )

        if case.shallow is not None:
            shallow = materialize(case, base / "shallow", case.shallow)
            _expect(problems, "visible tests after the shallow patch", run_node_tests(shallow), passed=True)
            shallow_hidden = materialize(case, base / "shallow_hidden", case.shallow, hidden=True)
            _expect(
                problems, "hidden tests after the shallow patch", run_node_tests(shallow_hidden, hidden), passed=False
            )
    return problems
