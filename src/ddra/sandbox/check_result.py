"""What a sandbox install or check returns, and the limits both ecosystems share.

Its own module so the Python installer (sandbox/python_sandbox.py) can use them without importing
sandbox/checks.py, which dispatches to it: no import cycle between the two.
"""

from dataclasses import dataclass

from ddra.sandbox.docker_runner import resource_name
from ddra.sandbox.egress.records import EgressRecord

INSTALL_TIMEOUT_S = 600
CHECK_TIMEOUT_S = 300
SETUP_FAILED = 120  # the check's work area could not be prepared (too small for repo + node_modules)


@dataclass(frozen=True)
class CheckResult:
    exit_code: int
    output_tail: str
    duration_s: float
    timed_out: bool
    egress: tuple[EgressRecord, ...] = ()  # install only: every request the proxy saw
    outcomes: dict[str, str] | None = None  # checks with a reporter of ours: test id -> outcome (verification.outcomes)
    # npm checks with a report: whether the results were made in worker or child processes, which the guard does
    # not check (verification.npm_marker). Evidence for the approver; None for every other check.
    results_from_workers: bool | None = None

    @property
    def passed(self) -> bool:
        return self.exit_code == 0 and not self.timed_out


def deps_volume(run_id: str) -> str:
    return resource_name(run_id, "deps")
