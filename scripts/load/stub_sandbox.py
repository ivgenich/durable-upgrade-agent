"""The fast stub sandbox for `--sandbox stub`: no Docker, the same check slot (DDRA_MAX_CONCURRENT_CHECKS).

It replaces checks.install_run, checks.run_check and checks.cleanup, as tests/integration/test_repair_round.py does.
Each check holds a slot for `check_s` seconds and each install sleeps as long without one (the real install takes
no check slot either, sandbox/checks.py); a check passes when src/greet.js calls the function
vendor/fmt.js exports (base: oldFormat in both; head: red; the scripted fix: green).
Numbers from this mode measure the service around the sandbox (queueing, DBOS, Postgres, GitHub calls), not
sandbox work.
"""

import time
from dataclasses import dataclass
from pathlib import Path

from ddra.sandbox import check_limits, checks
from ddra.sandbox.canonical_tree import CanonicalTree
from ddra.sandbox.checks import CheckResult


@dataclass(frozen=True)
class StubSandbox:
    check_s: float

    def _hold(self) -> None:
        with check_limits.slot():
            time.sleep(self.check_s)

    def install_run(
        self, tree: CanonicalTree, *, run_id: str, image: str, snapshot_dir: Path, sdists: object = ()
    ) -> CheckResult:
        snapshot_dir.mkdir(parents=True, exist_ok=True)
        tree.deps_snapshot = snapshot_dir
        time.sleep(self.check_s)
        return CheckResult(0, "installed (stub)", self.check_s, False)

    def run_check(
        self, tree: CanonicalTree, *, run_id: str, check_no: int, image: str, command: str, **_kw: object
    ) -> CheckResult:
        self._hold()
        called = "format" if b"fmt.format(" in tree.read("src/greet.js").content else "oldFormat"
        ok = f"function {called}(".encode() in tree.read("vendor/fmt.js").content
        tail = "pass" if ok else "TypeError: fmt.oldFormat is not a function"
        return CheckResult(0 if ok else 1, tail, self.check_s, False)


def patch(check_s: float) -> None:
    """Swap the sandbox calls the workflow steps make for the stub. Call before the app starts."""
    stub = StubSandbox(check_s)
    checks.install_run = stub.install_run
    checks.run_check = stub.run_check
    checks.cleanup = lambda run_id: None
