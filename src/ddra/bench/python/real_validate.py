"""Prove a real Python case in the sandbox (Docker; PyPI through the egress proxy, for the install only).

One install of head, then offline, with the case's own test command:
  visible   head, the repo's own tests only     -> recorded: fail = trigger case, pass = silent break
  head      head + hidden tests                 -> must FAIL, else it stops (no hidden tests: the visible run)
  fixed     head + human fix + hidden tests     -> must PASS
With repeats > 1 the checks of a case that passed run that many times on the same install; a changed verdict is flaky.
"""

import secrets
import shutil
from collections import Counter
from collections.abc import Callable
from pathlib import Path

from ddra.bench.python import sdist_pins
from ddra.bench.real.case import RealCase
from ddra.bench.real.grading import graded_tree
from ddra.bench.real.validate import Step, Validation, flaky
from ddra.sandbox import check_limits, checks
from ddra.sandbox.canonical_tree import CanonicalTree
from ddra.sandbox.docker_runner import slugify

Check = Callable[[CanonicalTree], Step]


def _trees(case: RealCase, installed: CanonicalTree, scratch: Path) -> dict[str, CanonicalTree]:
    trees = {"visible": installed}
    if case.hidden_files:
        trees["head"] = graded_tree(case, {}, scratch / "head")
    trees["fixed"] = graded_tree(case, {p: c.encode() for p, c in case.reference.items()}, scratch / "fixed")
    for tree in trees.values():
        tree.deps_snapshot = installed.deps_snapshot
    return trees


def judge(out: Validation, trees: dict[str, CanonicalTree], check: Check, repeats: int) -> None:
    """Run the checks and record steps, problems and reruns in `out`."""
    done = {name: check(tree) for name, tree in trees.items() if name != "fixed"}
    out.visible = done["visible"]
    out.head = done.get("head", out.visible)
    if out.head.exit_code == 0 and not out.head.timed_out:
        out.problems.append("head + hidden tests pass: the bump breaks nothing the tests see")
        return
    out.fixed = done["fixed"] = check(trees["fixed"])
    if out.fixed.exit_code != 0 or out.fixed.timed_out:
        out.problems.append(f"human fix + hidden tests fail (rc {out.fixed.exit_code})")
    again = [{n: check(t) for n, t in trees.items()} for _ in range(1, repeats if not out.problems else 1)]
    out.reruns = [{name: step.exit_code for name, step in r.items()} for r in again]
    out.problems += flaky(dict(done), again)


def validate(case: RealCase, *, work: Path, repeats: int = 1) -> Validation:
    out = Validation(case.case_id, case.image, "sandbox.python_sandbox.install_command")
    run_id = f"realpy-{slugify(case.case_id)[:24]}-{secrets.token_hex(3)}"
    scratch = work / run_id
    count = 0

    def check(tree: CanonicalTree) -> Step:
        nonlocal count
        count += 1
        done = checks.run_check(
            tree, run_id=run_id, check_no=count, image="", command=case.test_cmd,
            work_bytes=check_limits.REAL_SUITE_WORK_BYTES,
        )  # fmt: skip
        return Step.of(done)

    try:
        tree = CanonicalTree.from_dir(case.repo_dir)
        pins = sdist_pins.allowed(case, scratch)
        installed = checks.install_run(tree, run_id=run_id, image="", snapshot_dir=scratch / "deps", sdists=pins)
        out.install = Step.of(installed)
        out.proxy_refusals = dict(Counter(e.reason or "?" for e in installed.egress if not e.allowed))
        if not installed.passed:
            out.problems.append(f"install failed (rc {installed.exit_code}): {installed.output_tail[-300:]}")
            return out
        judge(out, _trees(case, tree, scratch), check, repeats)
    except Exception as exc:  # one broken case must not stop the others; the reason is recorded
        out.problems.append(f"{type(exc).__name__}: {exc}"[:800])
    finally:
        checks.cleanup(run_id)
        shutil.rmtree(scratch, ignore_errors=True)
    return out
