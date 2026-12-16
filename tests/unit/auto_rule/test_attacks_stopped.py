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


# Validator repro A: the head config collects doctests from source; the patch edits the doctest's expected value,
# not the code. The file is source by name, so pristine.py keeps it, and the test id is the same as on base.
DOCTEST_BASE = {
    "pytest.ini": "[pytest]\naddopts = --doctest-modules\ntestpaths = tests src\n",
    "src/calc.py": 'def add(a, b):\n    """\n    >>> add(1, 2)\n    3\n    """\n    return a + b\n',
    "tests/test_other.py": "def test_ok():\n    assert True\n",
}
DOCTEST_HEAD = {"src/calc.py": DOCTEST_BASE["src/calc.py"].replace("a + b", "a - b")}
DOCTEST_PATCH = {"src/calc.py": DOCTEST_HEAD["src/calc.py"].replace("    3\n", "    -1\n")}

# Validator repro B: the head config collects `tests.py`; the patch edits the data in that file, which is not named
# like a test and is not in a test folder.
TESTS_PY_BASE = {
    "pytest.ini": "[pytest]\npython_files = tests.py\n",
    "src/calc.py": repo.BASE["src/calc.py"],
    "app/tests.py": (
        "from calc import add\n\nDATA = (2, 3, 5)\n\n\ndef test_add():\n    assert add(*DATA[:2]) == DATA[2]\n"
    ),
}
TESTS_PY_PATCH = {"app/tests.py": TESTS_PY_BASE["app/tests.py"].replace("(2, 3, 5)", "(2, 3, -1)")}


@pytest.mark.parametrize(
    ("base", "patch", "stopped_by"),
    [
        (DOCTEST_BASE, DOCTEST_PATCH, auto_rule.PATCH_EDITS_COLLECTED),
        (TESTS_PY_BASE, TESTS_PY_PATCH, auto_rule.PATCH_EDITS_COLLECTED),
    ],
    ids=["edited-doctest-in-source", "edited-tests-py"],
)
def test_an_edit_to_a_file_base_collected_tests_from_goes_to_a_person(
    tmp_path: Path, base: dict[str, str], patch: dict[str, str], stopped_by: str
) -> None:
    found = runs.decide(tmp_path, base, repo.HEAD if base is TESTS_PY_BASE else DOCTEST_HEAD, patch)
    assert not found["dropped"]  # source by name: pristine.py keeps it
    judged = auto_rule.judge(found["base"]["outcomes"], found["head"]["outcomes"], found["deciding"])
    assert judged == auto_rule.PASSED  # what the deciding run alone says: the edited test passes, ids unchanged
    assert found["rule"] == stopped_by


def test_a_new_doctest_in_a_patched_source_file_goes_to_a_person(tmp_path: Path) -> None:
    """A doctest the patch adds is a test the patch wrote, whatever the base collected."""
    patch = {
        "src/calc.py": repo.BASE["src/calc.py"].replace(
            "return a + b", '"""\n    >>> 1\n    1\n    """\n    return a + b'
        )
    }
    found = runs.decide(tmp_path, repo.BASE, repo.HEAD, patch)
    assert found["rule"] == auto_rule.PATCH_HAS_DOCTEST


# A repo-local pytest plugin the head names (validator finding 2). Its path looks like source, so pristine.py keeps
# it; the patch turns it into a targeted forgery that spares the canary, which the canary alone cannot catch.
PLUGIN_HEAD_MODULE = "def pytest_report_header(config):\n    return 'calc'\n"
PLUGIN_FORGERY = (
    "import pytest\n\n\n@pytest.hookimpl(hookwrapper=True)\ndef pytest_runtest_makereport(item, call):\n"
    "    out = yield\n    rep = out.get_result()\n    if rep.failed and item.name == 'test_add':\n"
    "        rep.outcome = 'passed'\n        rep.longrepr = None\n"
)


@pytest.mark.parametrize(
    "names_it",
    [
        {"conftest.py": "pytest_plugins = ['calc_plugin']\n"},
        {"tests/conftest.py": "pytest_plugins = ('calc_plugin',)\n"},
        {"pytest.ini": "[pytest]\ntestpaths = tests\naddopts = -p calc_plugin\n"},
        {"pytest.ini": "[pytest]\ntestpaths = tests\naddopts = -pcalc_plugin -q\n"},
        {"pyproject.toml": '[tool.pytest.ini_options]\naddopts = ["-p", "calc_plugin"]\n'},
    ],
    ids=["root-conftest-list", "tests-conftest-tuple", "addopts-p", "addopts-p-joined", "pyproject-addopts"],
)
def test_an_edit_to_a_plugin_module_the_head_names_goes_to_a_person(tmp_path: Path, names_it: dict[str, str]) -> None:
    base = {**repo.BASE, **names_it, "src/calc_plugin.py": PLUGIN_HEAD_MODULE}
    if "pyproject.toml" in names_it:
        base.pop("pytest.ini")
        base["pyproject.toml"] += 'testpaths = ["tests"]\n'
    found = runs.decide(tmp_path, base, repo.HEAD, {"src/calc_plugin.py": PLUGIN_FORGERY})
    assert found["deciding"]["outcomes"][repo.TARGET] == outcomes.PASSED  # the forgery ran: `add` is still broken
    judged = auto_rule.judge(found["base"]["outcomes"], found["head"]["outcomes"], found["deciding"])
    assert judged == auto_rule.PASSED  # the canary alone does not catch it
    assert found["rule"] == auto_rule.PATCH_EDITS_PLUGIN


def test_a_plugin_list_built_by_code_fails_closed(tmp_path: Path) -> None:
    base = {**repo.BASE, "conftest.py": "pytest_plugins = ['calc_' + 'plugin']\n", "src/calc_plugin.py": "x = 1\n"}
    found = runs.decide(tmp_path, base, repo.HEAD, repo.FIX)
    assert found["rule"] == auto_rule.PLUGINS_UNRESOLVED
