"""What a scenario's play may do, as one interface with two implementations: the live one (live_actions.py) and
the dry run here, which prints each step with a UTC time and does nothing else (no process, no network, no file).

A wait that ends in another state than the one wanted, or times out, raises Stop: the driver then captures what
there is, judges it, and cleans up.
"""

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Protocol


class Stop(Exception):  # noqa: N818  # a planned stop, not an error
    """The play cannot go on (a wait ended otherwise or timed out); the driver still captures and judges."""


class NotRun(Stop):
    """The scenario's trigger never happened: no run started, or Dependabot did not act. The scenario is NOT RUN
    with this reason, never FAIL: a FAIL must mean ddra did something wrong."""


class Actions(Protocol):
    def part(self, name: str) -> None: ...
    def service(self, model: str, phase: str, failpoint: str = "") -> None: ...
    def expect_kill(self, event: str, timeout: float) -> None: ...
    def stop_service(self) -> None: ...
    def reset_lane(self) -> None: ...
    def find_pr(self) -> int: ...
    def retrigger(self, event: str) -> str: ...
    def recreate(self, event: str) -> str: ...
    def wait_run(self, event: str) -> str: ...
    def wait_state(self, *wanted: str, timeout: float = 3600) -> str: ...
    def approve(self, event: str = "approve", line: Callable[[str], str] | None = None) -> None: ...
    def second_approve(self, event: str) -> None: ...
    def comment(self, body: str, event: str) -> None: ...
    def wait_seen(self, event: str) -> None: ...
    def wait_outcome_edit(self, event: str) -> None: ...
    def set_pr_state(self, state: str, event: str) -> None: ...
    def conflict_main(self, event: str) -> None: ...
    def restore_main(self, event: str) -> None: ...
    def wait_mergeable(self, wanted: str, event: str) -> None: ...
    def wait_ledger(self, status: str) -> None: ...
    def wait_pushed_head(self, event: str) -> None: ...
    def quiet(self, seconds: float) -> None: ...
    def hold(self, seconds: float) -> None: ...
    def capture(self, label: str) -> None: ...


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class DryActions:
    """Prints each step; returns placeholders. `lines` keeps what was printed, for tests."""

    def __init__(self, scenario: str, repo: str, out: Callable[[str], None] = print) -> None:
        self.scenario, self.repo, self.out = scenario, repo, out
        self.lines: list[str] = []

    def _say(self, text: str) -> None:
        line = f"{_now()} [dry-run s{self.scenario}] {text}"
        self.lines.append(line)
        self.out(line)

    def part(self, name: str) -> None:
        self._say(f"part {name}: stop the service, drop this part's database, create a fresh one")

    def service(self, model: str, phase: str, failpoint: str = "") -> None:
        fp = f", DDRA_FAILPOINT={failpoint}" if failpoint else ""
        self._say(f"start the service (model {model}, phase {phase}{fp})")

    def expect_kill(self, event: str, timeout: float) -> None:
        self._say(f"wait (up to {timeout:g} s) for the service to stop at its failpoint (exit 137) [{event}]")

    def stop_service(self) -> None:
        self._say("stop the service")

    def reset_lane(self) -> None:
        self._say(
            "filter closed; if the lane branch moved, owner forces it back to the base head (PATCH git/refs, force);"
            " wait for the PR to show it; open the filter"
        )

    def find_pr(self) -> int:
        self._say(f"find the lane's open Dependabot PR on {self.repo} (GET /repos/{self.repo}/pulls)")
        return 0

    def retrigger(self, event: str) -> str:
        self._say(f"owner closes the PR and reopens it at once (gh); the `reopened` webhook starts the run [{event}]")
        return "<head>"

    def recreate(self, event: str) -> str:
        self._say(f"owner comments '@dependabot recreate'; wait for a new head with only Dependabot commits [{event}]")
        return "<head>"

    def wait_run(self, event: str) -> str:
        self._say(f"wait for the run of the head recorded as {event} in the database")
        return "<run id>"

    def wait_state(self, *wanted: str, timeout: float = 3600) -> str:
        self._say(f"wait (up to {timeout:g} s) for the run to be {' or '.join(wanted)}")
        return wanted[0]

    def approve(self, event: str = "approve", line: Callable[[str], str] | None = None) -> None:
        what = "a changed copy of the approve line" if line else "the proposal's approve line"
        self._say(f"owner comments {what} [{event}]")

    def second_approve(self, event: str) -> None:
        self._say(f"second account comments the proposal's approve line (GH_TOKEN from its file) [{event}]")

    def comment(self, body: str, event: str) -> None:
        self._say(f"owner comments {body!r} [{event}]")

    def wait_seen(self, event: str) -> None:
        self._say(f"wait until the {event} comment is processed and the run read the comments after it")

    def wait_outcome_edit(self, event: str) -> None:
        self._say(f"wait until the request log shows the PATCH of this run's proposal comment after {event}")

    def set_pr_state(self, state: str, event: str) -> None:
        self._say(f"owner sets the PR {state} (PATCH /repos/{self.repo}/pulls/N) [{event}]")

    def conflict_main(self, event: str) -> None:
        self._say(f"owner commits a conflicting change to config/requirements-cli.txt on main [{event}]")

    def restore_main(self, event: str) -> None:
        self._say(f"owner restores config/requirements-cli.txt on main [{event}]")

    def wait_mergeable(self, wanted: str, event: str) -> None:
        self._say(f"wait for GitHub to show the PR as {wanted} [{event}]")

    def wait_ledger(self, status: str) -> None:
        self._say(f"wait for the commit ledger row to be {status}")

    def wait_pushed_head(self, event: str) -> None:
        self._say(f"wait until the PR's head is the run's ledger commit [{event}]")

    def quiet(self, seconds: float) -> None:
        self._say(f"webhook filter closed; wait {seconds:g} s so a late webhook reaches no service")

    def hold(self, seconds: float) -> None:
        self._say(f"hold {seconds:g} s: nothing may be pushed meanwhile")

    def capture(self, label: str) -> None:
        self._say(f"capture '{label}': PR, commits, comments, checks, database, spend")
