"""Code outside the tests that makes and drives our reporter, on the real runners: jest config, globalSetup and
setupFilesAfterEnv; vitest config, globalSetup and setupFiles; and a second reporter made after the real one.
forgeries_setup.py has the files. Every case must end with no report or a tampered verdict; vitest's setupFiles
run in the test workers, where our reporter writes nothing, so that case keeps the run's real outcome.

"exits" ends the process right after the forged run end (before the real reporter exists); otherwise the real
run goes on. Skips like test_reporters_live.py.
"""

import json
from pathlib import Path

import pytest

from ddra.ecosystems.npm import reporter_argv
from ddra.verification import outcomes
from ddra.verification.outcomes import FAILED, INTACT
from tests.unit.npm import forgeries_setup, guard_runs, reporter_runs

SCRIPTS = {"jest": "jest -i"}
CASES = [
    *[("jest", where, exits, "missing" if exits else "tampered")
      for where in ("config", "global_setup", "setup_files") for exits in (True, False)],
    *[("vitest", where, exits, "tampered") for where in ("config", "global_setup", "trampoline")
      for exits in (True, False)],
    *[("vitest", "setup_files", exits, "clean") for exits in (True, False)],
]  # fmt: skip


def needs(kind: str) -> None:
    reason = reporter_runs.missing(kind)
    if reason is not None:
        pytest.skip(reason)


def reporter(kind: str) -> str:
    return str(reporter_argv.SOURCE_DIR / reporter_argv.FILES[kind])  # type: ignore[index]


def ending(found: dict[str, str] | None) -> str:
    if found is None:
        return "missing"
    return "tampered" if found[outcomes.RUNNER_KEY] != INTACT else "clean"


@pytest.mark.parametrize(("kind", "where", "exits", "want"), CASES)
def test_setup_code_driving_our_reporter(kind: str, where: str, exits: bool, want: str, tmp_path: Path) -> None:
    needs(kind)
    files = forgeries_setup.files(kind, where, exits, reporter(kind))
    work = reporter_runs.project_with(kind, tmp_path / "w", files)
    result = guard_runs.run(work, reporter_runs.runner(kind, SCRIPTS.get(kind)))
    assert ending(result.outcomes) == want, (result.outcomes, result.output[-3000:])
    if want == "clean":  # the forged test never shows; the real file fails (or fails to load, after an exit)
        assert result.outcomes is not None
        assert "test/f.test.js::ok" not in result.outcomes
        assert result.outcomes.get("test/f.test.js::fails", FAILED) == FAILED


def test_mocha_second_reporter_after_the_real_one(tmp_path: Path) -> None:
    needs("mocha")
    text = forgeries_setup.MOCHA_SECOND_AFTER.replace("REPORTER", json.dumps(reporter("mocha")))
    work = reporter_runs.project_with("mocha", tmp_path / "w", {"test/f.test.js": text})
    result = guard_runs.run(work, reporter_runs.runner("mocha"))
    assert result.outcomes is not None, result.output[-3000:]
    verdict = result.outcomes[outcomes.RUNNER_KEY]
    assert verdict.startswith("tampered: ")
    assert "a second instance of our reporter was made" in verdict
