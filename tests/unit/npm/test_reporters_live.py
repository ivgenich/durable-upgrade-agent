"""Our reporters on the real runners: the fixture projects under tests/fixtures/npm_reporters, run with the argv
reporter_argv.instrument builds from the Runner step 1 detects, then read by verification.npm_report.

Each fixture has a pass, a fail, a skip, a todo, nested describes, two tests with the same name, a suite whose
hook throws, a file that throws at import, and a file the "patch" deletes. The expected dicts list every test,
so they also show the reporter did not change which tests ran.

Skips without node 20+, or without the pinned runner in the cache (reporter_runs.py says how to install it).
"""

from pathlib import Path

import pytest

from ddra.ecosystems.npm.test_runner import Runner, parse
from ddra.verification import npm_report
from ddra.verification.npm_compare import compare
from ddra.verification.npm_report import RUNNER_MADE
from ddra.verification.outcomes import COLLECT_ERROR, ERROR, FAILED, PASSED, SKIPPED
from tests.unit.npm import reporter_runs

BASIC = "test/basic.test.js::"
DELETED = "test/deleted.test.js::goes away"
BROKEN = "test/broken.test.js"
RM_BROKEN = RUNNER_MADE + BROKEN  # a runner-made entry (npm_report.RUNNER_MADE)
RM_BASIC = RUNNER_MADE + BASIC
COMMON = {
    BASIC + "adds": PASSED,
    BASIC + "fails": FAILED,
    BASIC + "skipped": SKIPPED,
    BASIC + "later": SKIPPED,
    BASIC + "outer \u203a inner \u203a deep": PASSED,
    BASIC + "outer \u203a same name": PASSED,
    BASIC + "outer \u203a same name#2": FAILED,
    DELETED: PASSED,
}
EXPECTED = {
    "jest": COMMON | {BASIC + "hooked \u203a never runs": FAILED, RM_BROKEN: COLLECT_ERROR},
    "vitest": COMMON
    | {BASIC + "hooked \u203a never runs": ERROR, RM_BASIC + "hooked": ERROR, RM_BROKEN: COLLECT_ERROR},
    # mocha stops the whole run when a file throws at import (see test_mocha_import_error_leaves_no_report).
    "mocha": COMMON
    | {BASIC + "hooked \u203a never runs": ERROR, RM_BASIC + 'hooked \u203a "before all" hook for "never runs"': ERROR},
    "node_test": COMMON
    | {
        BASIC + "hooked \u203a never runs": ERROR,
        RM_BASIC + "hooked": ERROR,
        BASIC + "with subtests \u203a child": PASSED,
        BASIC + "with subtests": PASSED,
        RM_BROKEN: COLLECT_ERROR,
    },
}
KINDS = tuple(EXPECTED)
# What each fixture drops on every run: mocha cannot run with the file that throws at import.
ALWAYS_DROP = {"mocha": (BROKEN,)}


def needs(kind: str) -> None:
    reason = reporter_runs.missing(kind)
    if reason is not None:
        pytest.skip(reason)


def outcomes(kind: str, work: Path, drop: tuple[str, ...] = (), script: str | None = None) -> dict[str, str]:
    found = reporter_runs.runner(kind, script)
    result = reporter_runs.run(reporter_runs.project(kind, work, ALWAYS_DROP.get(kind, ()) + drop), found)
    assert result.report is not None, result.output[-3000:]
    assert result.returncode != 0  # the fixture has failing tests
    parsed = npm_report.parse(result.report)
    assert parsed is not None
    return parsed


@pytest.mark.parametrize("kind", KINDS)
def test_full_run(kind: str, tmp_path: Path) -> None:
    needs(kind)
    assert outcomes(kind, tmp_path / "w") == EXPECTED[kind]


@pytest.mark.parametrize("kind", KINDS)
def test_deleted_file_is_a_lost_test(kind: str, tmp_path: Path) -> None:
    needs(kind)
    base = outcomes(kind, tmp_path / "base")
    patched = outcomes(kind, tmp_path / "patched", drop=("test/deleted.test.js",))
    assert patched == {t: o for t, o in EXPECTED[kind].items() if t != DELETED}
    reasons = dict(compare(base, base, patched))
    assert DELETED in reasons["test_outcome_regressed"]
    assert "test_count_reduced" in reasons


@pytest.mark.parametrize("kind", KINDS)
def test_the_usual_output_still_prints(kind: str, tmp_path: Path) -> None:
    needs(kind)
    found = reporter_runs.runner(kind)
    result = reporter_runs.run(reporter_runs.project(kind, tmp_path / "w", ALWAYS_DROP.get(kind, ())), found)
    assert "fails" in result.output  # every runner's usual output names a failing test
    assert "same name" in result.output


def test_mocha_import_error_leaves_no_report(tmp_path: Path) -> None:
    """mocha loads every file before it runs any test; one that throws ends the run, so there is no report and
    the check fails closed (test_report_missing)."""
    needs("mocha")
    result = reporter_runs.run(reporter_runs.project("mocha", tmp_path / "w"), reporter_runs.runner("mocha"))
    assert result.returncode != 0
    assert result.report is None
    assert "broken at import" in result.output


@pytest.mark.parametrize(("kind", "script"), [("jest", "jest --forceExit"), ("mocha", "mocha --exit")])
def test_force_exit_flags_we_accept_keep_the_report(kind: str, script: str, tmp_path: Path) -> None:
    needs(kind)
    assert outcomes(kind, tmp_path / "w", script=script) == EXPECTED[kind]


def test_node_test_force_exit_cuts_off_the_report(tmp_path: Path) -> None:
    """Why step 1 refuses `--test-force-exit`: node ends the process before our reporter's last write."""
    needs("node_test")
    work = reporter_runs.project("node_test", tmp_path / "w")
    forced = reporter_runs.run(work, Runner("node_test", ("node", "--test", "--test-force-exit")))
    assert forced.report is None
    assert parse("node --test --test-force-exit") is None
