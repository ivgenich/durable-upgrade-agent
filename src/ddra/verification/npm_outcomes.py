"""Per-test outcomes for npm: the one switch, and which detected Runners get the check.

The pieces: the reporters, the guard and the summariser (ecosystems/npm/reporters), the argv and env that attach
them (ecosystems.npm.instrument), the check script that runs them in the sandbox (sandbox.npm_check_script), the
marker reader (verification.npm_marker, npm_report) and the comparison (verification.npm_compare).

A run gets the npm check only when all of these hold:
- the switch NPM_PER_TEST_ENABLED is on;
- the check runs `npm test` and `scripts.test` on the base tree starts one runner we know (jest, vitest, mocha,
  node:test), with no chain, workspace or pre/post script (ecosystems.npm.test_runner);
- no coverage wrapper (nyc, c8) starts the runner: the guard cannot check the child process it starts.
Anything else keeps the old check (the exit code plus the source checks), with a status that says why
(verification.outcomes.status). A base run that gives no report of ours (an older runner major, a setup the
reporter does not cope with) also falls back, with its own status (outcomes.after_base and npm_compare).

The check is evidence only. `auto` is off for every ecosystem (workflows/push_route.py), so a person approves
every patch; the npm check adds findings and warnings for that person and never enables a push. Known bypasses
are in docs/THREAT_MODEL.md, "The npm per-test check is evidence only".
"""

from typing import Protocol

NPM_PER_TEST_ENABLED = True


class Runner(Protocol):
    """The detected runner (ecosystems.npm.test_runner.Runner). A protocol, so verification needs nothing from the
    ecosystems layer above it."""

    @property
    def kind(self) -> str: ...

    @property
    def wrapped(self) -> bool: ...


def runner(npm_runner: Runner | None) -> str | None:
    """The runner that gives a report of ours, or None: the switch is off, the repo runs a script, or a coverage
    wrapper starts the runner."""
    if not NPM_PER_TEST_ENABLED or npm_runner is None or npm_runner.wrapped:
        return None
    return npm_runner.kind
