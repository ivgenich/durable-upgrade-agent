"""Prove a real case behaves as the suite needs, in the hardened sandbox (Docker; network only for the install).

One install per case (`npm ci --ignore-scripts` or yarn v1 on head: the sandbox's own install path, picked by the
lockfile), then three offline checks:
  visible   head, the repo's own tests only       -> recorded: fail = "trigger" case, pass = "silent_break"
  head      head + hidden tests                   -> must FAIL (the bump breaks something the tests see)
  fixed     head + human fix + hidden tests       -> must PASS (the fix goes through the agent's write allowlist)
"""

import secrets
import shutil
import time
from collections import Counter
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


def validate(case: RealCase, *, work: Path, maxsockets: int | None = None) -> Validation:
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
    except Exception as exc:  # one broken case must not stop the others; the reason is recorded
        out.problems.append(f"{type(exc).__name__}: {exc}"[:800])
    finally:
        checks.cleanup(run_id)
        shutil.rmtree(scratch, ignore_errors=True)
    return out
