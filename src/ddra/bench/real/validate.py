"""Prove a real case behaves as the suite needs, in the hardened sandbox (Docker; network only for the install).

One install per case (`npm ci --ignore-scripts` or yarn v1 on head: the sandbox's own install path, picked by the
lockfile), then three offline checks:
  visible   head, the repo's own tests only       -> recorded: fail = "trigger" case, pass = "silent_break"
  head      head + hidden tests                   -> must FAIL (the bump breaks something the tests see)
  fixed     head + human fix + hidden tests       -> must PASS (the fix goes through the agent's write allowlist)
With repeats > 1 the three checks of a case that passed run that many times on the same install; a check whose
pass/fail verdict changes between runs makes the case flaky, which is a problem (the case is not valid).
"""

import secrets
import shutil
import time
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path

from ddra.bench.real.case import RealCase
from ddra.bench.real.grading import graded_tree
from ddra.sandbox import check_limits, checks, installers
from ddra.sandbox.canonical_tree import CanonicalTree
from ddra.sandbox.checks import CheckResult
from ddra.sandbox.docker_runner import docker, slugify
from ddra.sandbox.path_policy import PolicyError

PULL_TIMEOUT_S = 1800
INSTALL_ATTEMPTS = 2  # an install the egress proxy refused as "busy" is retried once (see _proxy_busy)


@dataclass
class Step:
    exit_code: int
    seconds: float
    timed_out: bool = False
    tail: str = ""

    @classmethod
    def of(cls, result: CheckResult) -> Step:
        return cls(result.exit_code, round(result.duration_s, 1), result.timed_out, result.output_tail[-1500:])


@dataclass
class Validation:
    task_id: str
    image: str
    install_cmd: str = ""
    install_attempts: int = 0
    proxy_refusals: dict[str, int] = field(default_factory=dict)  # egress proxy refusals of the last install, by reason
    pull_s: float = 0.0
    install: Step | None = None
    visible: Step | None = None
    head: Step | None = None
    fixed: Step | None = None
    problems: list[str] = field(default_factory=list)
    reruns: list[dict[str, int]] = field(default_factory=list)  # exit codes of repeats 2..n, by check

    @property
    def ok(self) -> bool:
        return not self.problems

    @property
    def case_set(self) -> str:
        return "trigger" if self.visible is not None and self.visible.exit_code != 0 else "silent_break"

    def as_dict(self) -> dict[str, object]:
        return asdict(self) | {"ok": self.ok, "set": self.case_set}


def pull(image: str) -> float:
    """Pull `image` if it is not present. Returns the seconds spent (0 when already present)."""
    if docker(["image", "inspect", "--format", "{{.Id}}", image]).exit_code == 0:
        return 0.0
    start = time.monotonic()
    done = docker(["pull", "-q", image], timeout_s=PULL_TIMEOUT_S)
    if done.exit_code != 0 or done.timed_out:
        raise RuntimeError(f"docker pull {image} failed: {done.output[-500:]}")
    return round(time.monotonic() - start, 1)


def _proxy_busy(result: CheckResult) -> int:
    """How many tunnels the sandbox's egress proxy refused as "busy" (its concurrent-tunnel cap) in this install."""
    return sum(1 for e in result.egress if e.reason == "busy")


def _install(case: RealCase, tree: CanonicalTree, run_id: str, scratch: Path, out: Validation, cmd: str) -> CheckResult:
    for attempt in range(1, INSTALL_ATTEMPTS + 1):
        out.install_attempts = attempt
        result = checks.install(tree, run_id=run_id, image=case.image, snapshot_dir=scratch / "deps", command=cmd)
        out.proxy_refusals = dict(Counter(e.reason or "?" for e in result.egress if not e.allowed))
        if result.passed or not _proxy_busy(result):
            return result
    out.problems.append(f"egress proxy refused {_proxy_busy(result)} tunnels as busy in every install attempt")
    return result


def _check(tree: CanonicalTree, case: RealCase, run_id: str, no: int) -> Step:
    work = check_limits.REAL_SUITE_WORK_BYTES  # real repos: promptfoo's node_modules alone is ~2.5 GB
    return Step.of(
        checks.run_check(tree, run_id=run_id, check_no=no, image=case.image, command=case.test_cmd, work_bytes=work)
    )


def install_command(tree: CanonicalTree, maxsockets: int | None) -> str:
    """The sandbox's own install command for `tree`, optionally capping npm's open sockets (validate_cli
    --npm-maxsockets; npm only)."""
    installer = installers.for_tree(tree)
    if maxsockets is None or installer.kind != "npm":
        return installer.command
    return f"{installer.command} --maxsockets={maxsockets}"


def _passed(step: Step | None) -> bool | None:
    return None if step is None else step.exit_code == 0 and not step.timed_out


def flaky(first: Mapping[str, Step | None], reruns: Sequence[Mapping[str, Step]]) -> list[str]:
    """The checks whose verdict (pass or fail) differs between the first run and any rerun."""
    return [
        f"flaky: {name} {'passed' if _passed(step) else 'failed'} on run 1, not on run {n}"
        for n, again in enumerate(reruns, start=2)
        for name, step in first.items()
        if name in again and _passed(step) != _passed(again[name])
    ]


def validate(case: RealCase, *, work: Path, maxsockets: int | None = None, repeats: int = 1) -> Validation:
    """Run the four sandbox steps for `case`. Only containers and volumes of this run are created and removed."""
    out = Validation(case.case_id, case.image)
    run_id = f"realval-{slugify(case.case_id)[:24]}-{secrets.token_hex(3)}"
    scratch = work / run_id
    try:
        out.pull_s = pull(case.image)
        tree = CanonicalTree.from_dir(case.repo_dir)
        out.install_cmd = install_command(tree, maxsockets)
        installed = _install(case, tree, run_id, scratch, out, out.install_cmd)
        out.install = Step.of(installed)
        if not installed.passed:
            out.problems.append(f"install failed (rc {installed.exit_code})")
            return out
        out.visible = _check(tree, case, run_id, 1)
        head = graded_tree(case, {}, scratch / "head")
        head.deps_snapshot = tree.deps_snapshot
        out.head = _check(head, case, run_id, 2)
        if out.head.exit_code == 0 and not out.head.timed_out:
            out.problems.append("head + hidden tests pass: the bump breaks nothing the tests see")
        try:
            fixed = graded_tree(case, {p: c.encode() for p, c in case.reference.items()}, scratch / "fixed")
        except PolicyError as exc:
            out.problems.append(f"human fix refused by the write allowlist: {exc}")
            return out
        fixed.deps_snapshot = tree.deps_snapshot
        out.fixed = _check(fixed, case, run_id, 3)
        if out.fixed.exit_code != 0 or out.fixed.timed_out:
            out.problems.append(f"human fix + hidden tests fail (rc {out.fixed.exit_code})")
        reruns: list[dict[str, Step]] = []
        for n in range(1, repeats if not out.problems else 1):  # an invalid case needs no flakiness check
            trees = {"visible": tree, "head": head, "fixed": fixed}
            reruns.append({k: _check(t, case, run_id, 3 * n + i + 1) for i, (k, t) in enumerate(trees.items())})
        out.reruns = [{k: s.exit_code for k, s in r.items()} for r in reruns]
        out.problems += flaky({"visible": out.visible, "head": out.head, "fixed": out.fixed}, reruns)
    except Exception as exc:  # one broken case must not stop the others; the reason is recorded
        out.problems.append(f"{type(exc).__name__}: {exc}"[:800])
    finally:
        checks.cleanup(run_id)
        shutil.rmtree(scratch, ignore_errors=True)
    return out
