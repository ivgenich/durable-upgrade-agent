"""verification/collected.py: patch paths that hold a test the base run collected, and patched doctests."""

import base64

import pytest

from ddra.verification import collected

RUNNER = "ddra:runner"


def _b64(text: str) -> str:
    return base64.b64encode(text.encode()).decode()


@pytest.mark.parametrize(
    ("path", "test_id"),
    [
        ("tests/test_a.py", "tests.test_a::test_x"),
        ("tests/test_a.py", "tests.test_a.TestX::test_y"),  # a class in the file
        ("src/calc.py", "src.calc::calc.add"),  # a doctest collected from source
        ("app/tests.py", "app.tests::test_add"),  # python_files = tests.py
        ("pkg/src/calc.py", "src.calc::calc.add"),  # rootdir below the repo root
        ("pkg/__init__.py", "pkg::pkg"),  # a doctest in a package's __init__
    ],
)
def test_a_patch_path_a_base_test_came_from_is_found(path: str, test_id: str) -> None:
    assert collected.touched([path], {RUNNER: "intact", test_id: "passed"}, skip=(RUNNER,)) == [path]


@pytest.mark.parametrize(
    ("path", "test_id"),
    [
        ("src/calc.py", "tests.test_calc::test_add"),
        ("src/calc.py", "src.calc_extra::test_x"),  # a longer module name, not a submodule
        ("src/calc.txt", "src.calc::x"),  # not Python
    ],
)
def test_other_paths_are_not(path: str, test_id: str) -> None:
    assert collected.touched([path], {test_id: "passed"}) == []


def test_the_runner_key_and_no_report_match_nothing() -> None:
    assert collected.touched(["ddra:runner.py"], {RUNNER: "intact"}, skip=(RUNNER,)) == []
    assert collected.touched(["src/calc.py"], None) == []


def test_a_doctest_prompt_or_undecodable_text_in_a_patched_file_is_found() -> None:
    patch = {"src/a.py": _b64('"""\n>>> 1\n1\n"""\n'), "src/b.py": _b64("x = 1\n"), "src/c.py": "not base64!"}
    assert collected.doctests(patch) == ["src/a.py", "src/c.py"]
