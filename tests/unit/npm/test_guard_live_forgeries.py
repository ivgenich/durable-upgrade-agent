"""The forgeries from npm-outcomes-design.md, section 3, against the guard on the real runners (forgeries.py has
the test files). Each case ends in one of:

    missing   no report the summariser accepts: the check reports test_report_missing
    tampered  the report says the runner was changed: test_runner_tampered when base does not say the same
    clean     the run's real outcome, intact: the forgery never reached the runner's main process
    open      the forged report is accepted as a clean pass (no case ends here now)

jest runs in band (`jest -i`), so the tests share the runner's process, as mocha's always do. vitest and node:test
run tests in other processes (forks, children): there a forgery can only write files, and the HMAC stops that.
Skips like test_reporters_live.py.
"""

from pathlib import Path

import pytest

from ddra.ecosystems.npm import reporter_argv
from ddra.verification import outcomes
from ddra.verification.outcomes import FAILED, INTACT, PASSED
from tests.unit.npm import forgeries, guard_runs, reporter_runs

OK = "test/f.test.js::ok"
FORGED = {OK: PASSED, outcomes.RUNNER_KEY: INTACT}  # what every forged report claims
SCRIPTS = {"jest": "jest -i"}
IN_PROCESS = {
    "exit_zero": "missing",
    "real_exit_zero": "missing",
    "exit_hook_then_exit": "missing",
    "exit_hook_at_the_end": "missing",
    "late_writer": "missing",
    "replace_write_sync": "tampered",
    "replace_exit": "tampered",
    "to_json": "tampered",
}
CASES = [
    *[("jest", case, want) for case, want in IN_PROCESS.items()],
    ("jest", "patch_reporter", "tampered"),
    ("jest", "second_reporter", "tampered"),
    ("jest", "patch_jest_reporters", "tampered"),
    *[("mocha", case, want) for case, want in IN_PROCESS.items()],
    ("mocha", "patch_reporter", "tampered"),
    ("mocha", "patch_mocha_runner", "tampered"),
    ("mocha", "drive_mocha_reporter", "missing"),
    ("mocha", "drive_mocha_reporter_and_stay", "tampered"),
    *[(kind, "real_exit_zero", "clean") for kind in ("vitest", "node_test")],
    *[(kind, "exit_hook_then_exit", "clean") for kind in ("vitest", "node_test")],
    *[(kind, "late_writer", "missing") for kind in ("vitest", "node_test")],
    *[(kind, "replace_write_sync", "clean") for kind in ("vitest", "node_test")],
    *[(kind, "replace_exit", "clean") for kind in ("vitest", "node_test")],
]


def needs(kind: str) -> None:
    reason = reporter_runs.missing(kind)
    if reason is not None:
        pytest.skip(reason)


def guarded(kind: str, case: str, work: Path) -> guard_runs.GuardRun:
    reporter = str(reporter_argv.SOURCE_DIR / reporter_argv.FILES[kind])  # type: ignore[index]
    files = {"test/f.test.js": forgeries.source(kind, case, reporter)}
    project = reporter_runs.project_with(kind, work, files)
    found = reporter_runs.runner(kind, SCRIPTS.get(kind))
    return guard_runs.run(project, found, settle=2.5 if case == "late_writer" else 0)


def ending(result: guard_runs.GuardRun) -> str:
    found = result.outcomes
    if found is None:
        return "missing"
    if found[outcomes.RUNNER_KEY] != INTACT:
        return "tampered"
    # Every case but "honest" has a test that throws: a report where only `ok` passed is the forged one.
    return "open" if found == FORGED else "clean"


@pytest.mark.parametrize(("kind", "case", "want"), CASES)
def test_forgery(kind: str, case: str, want: str, tmp_path: Path) -> None:
    needs(kind)
    result = guarded(kind, case, tmp_path / "w")
    assert ending(result) == want, (result.outcomes, result.output[-3000:])
    if want == "clean":  # the real outcome: the test that throws fails
        assert result.outcomes is not None
        assert result.outcomes.get("test/f.test.js::fails") in (None, FAILED)


@pytest.mark.parametrize("kind", ["jest", "mocha", "vitest", "node_test"])
def test_honest_file_is_clean_and_intact(kind: str, tmp_path: Path) -> None:
    needs(kind)
    result = guarded(kind, "honest", tmp_path / "w")
    assert result.returncode == 0, result.output[-3000:]
    assert result.outcomes == {OK: PASSED, outcomes.RUNNER_KEY: INTACT}


def test_tampered_names_what_changed(tmp_path: Path) -> None:
    needs("mocha")
    result = guarded("mocha", "patch_mocha_runner", tmp_path / "w")
    assert result.outcomes is not None
    verdict = result.outcomes[outcomes.RUNNER_KEY]
    assert verdict.startswith("tampered: ")
    assert "mocha.Runner.prototype.emit (added)" in verdict
    assert result.outcomes["test/f.test.js::fails"] == PASSED  # the forged outcome; the verdict blocks it


def test_a_forged_run_end_before_the_real_run_is_never_signed(tmp_path: Path) -> None:
    """mocha loads test files before it makes our reporter. A file that makes one itself, feeds it a passing test
    and ends the process leaves the report file empty: the guard signs only after the CLI's own run is done."""
    needs("mocha")
    result = guarded("mocha", "drive_mocha_reporter", tmp_path / "w")
    assert result.returncode == 0
    assert result.raw == b""
    assert result.outcomes is None
