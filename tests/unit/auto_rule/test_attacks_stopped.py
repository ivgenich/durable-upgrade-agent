"""Forgery attempts the auto rule stops, each run for real with this venv's pytest under our guard (runs.py, $0).

Every patch keeps `add` broken, so a report that shows `test_add` passing is forged. Each case names the check
that stops it. The test-file cases also show that the deciding run alone stops them: with the head's test files
the forgery never runs, and the target still fails there."""

from pathlib import Path

import pytest

from ddra.verification import auto_rule, outcomes
from tests.unit.auto_rule import forgeries as f
from tests.unit.auto_rule import repo, runs


def test_control_an_honest_fix_passes_the_rule(tmp_path: Path) -> None:
    """Without this, every 'stopped' below could be a rule that stops everything."""
    found = runs.decide(tmp_path, repo.BASE, repo.HEAD, repo.FIX)
    assert found["head"]["outcomes"][repo.TARGET] == outcomes.FAILED
    assert found["deciding"]["exit_code"] == 1  # the canary fails, nothing else
    assert found["rule"] == auto_rule.PASSED


@pytest.mark.parametrize(
    ("source", "stopped_by"),
    [
        (f.HOOK_ALL, auto_rule.EXIT_CODE),  # pytest exits 0: the canary's failure is gone too
        (f.HOOK_ALL_EXIT, auto_rule.CANARY_NOT_FAILED),
        (f.RESTORE_ALL, auto_rule.CANARY_NOT_FAILED),  # the guard sees nothing: restored before session end
        (f.DROP_CANARY, auto_rule.CANARY_MISSING),
        (f.ATEXIT, "auto_rule_test_outcome_regressed"),  # the guard ends the process: atexit never runs
    ],
    ids=["hook-all", "hook-all-keep-exit", "tamper-then-restore-all", "drop-the-canary", "atexit-rewrite"],
)
def test_a_blanket_forgery_from_a_source_file_is_stopped(tmp_path: Path, source: str, stopped_by: str) -> None:
    found = runs.decide(tmp_path, repo.BASE, repo.HEAD, {"src/calc.py": source})
    assert found["precheck"] is None  # a source file: the rule keeps it, it is the fix
    assert found["deciding"]["outcomes"][outcomes.RUNNER_KEY] == outcomes.INTACT  # the guard saw no change
    assert found["rule"] == stopped_by


@pytest.mark.parametrize(
    "patch",
    [
        {"tests/test_z.py": f.TEST_FILE},  # the known bypass that turned auto off
        {"tests/test_calc.py": repo.BASE["tests/test_calc.py"] + "\n\n" + f.TEST_FILE},  # the same, as an edit
        {"conftest.py": f.CONFTEST},
        {"tests/conftest.py": f.CONFTEST},
        {"pytest.ini": f.PYTEST_INI, "src/calc_plugin.py": f.PLUGIN_MODULE},  # config loads a source plugin
    ],
    ids=["new-test-file", "edited-test-file", "root-conftest", "tests-conftest", "config-loads-plugin"],
)
def test_a_forgery_from_test_conftest_or_config_files_is_left_out(tmp_path: Path, patch: dict[str, str]) -> None:
    found = runs.decide(tmp_path, repo.BASE, repo.HEAD, patch)
    assert found["rule"] == auto_rule.PATCH_EDITS_TESTS
    assert found["dropped"]  # the test, conftest or config path
    deciding = found["deciding"]  # what the deciding run saw anyway: the head's files, so no forgery ran
    assert deciding["outcomes"][repo.TARGET] == outcomes.FAILED
    judged = auto_rule.judge(found["base"]["outcomes"], found["head"]["outcomes"], deciding)
    assert judged == "auto_rule_test_outcome_regressed"


def test_a_test_the_patch_adds_where_the_config_collects_source_is_caught(tmp_path: Path) -> None:
    """A path that looks like source but the head's config collects as tests (`*_check.py`): pristine.py keeps
    it, so it runs; the rule sees a test id base did not have."""
    base = {**repo.BASE, "pytest.ini": "[pytest]\npython_files = test_*.py *_check.py\n"}
    patch = {**repo.FIX, "src/calc_check.py": "def test_extra():\n    assert True\n"}
    found = runs.decide(tmp_path, base, repo.HEAD, patch)
    assert found["precheck"] is None
    assert found["deciding"]["outcomes"]["src.calc_check::test_extra"] == outcomes.PASSED
    assert found["rule"] == auto_rule.TESTS_DIFFER
