"""Per-test outcomes for npm: the one switch, and what the detected Runner gives while it is off.

The reporters, the guard and the summariser exist (ecosystems/npm/reporters, attached by
ecosystems.npm.instrument, read by verification.npm_marker and npm_report, compared by verification.npm_compare)
but nothing runs them yet. The sandbox wiring comes later (docs: npm-outcomes-design.md, section 8, step 5).
Until then NPM_PER_TEST_ENABLED is False, and:
- `outcomes.status` is None for every npm run, whatever its Runner (no per-test check, as before);
- `outcomes.reported` is False, so the verdict and the bench need no npm report;
- `instrument` returns the command unchanged.
So the push route, the verdict, the proposal and every bench result stay as they were. The later steps flip this
one constant; the callers already pass the Runner.
"""

from typing import Protocol

NPM_PER_TEST_ENABLED = False


class Runner(Protocol):
    """The detected runner (ecosystems.npm.test_runner.Runner). A protocol, so verification needs nothing from the
    ecosystems layer above it."""

    @property
    def kind(self) -> str: ...


def runner(npm_runner: Runner | None) -> str | None:
    """The runner that gives a report of ours, or None: the switch is off, or the repo runs a script."""
    if not NPM_PER_TEST_ENABLED or npm_runner is None:
        return None
    return npm_runner.kind


def instrument(test_cmd: str, npm_runner: Runner | None) -> str:
    """The command the check runs. Unchanged while the switch is off, and for a script runner."""
    if runner(npm_runner) is None:
        return test_cmd
    raise NotImplementedError("the npm check is not wired into the sandbox yet (npm-outcomes-design.md, step 5)")
