"""scripts/ci_skips.py: a skip with a reason CI does not expect fails, and so does an empty report."""

from pathlib import Path

import pytest

from scripts import ci_skips

PASSED = '<testcase classname="tests.unit.test_a" name="test_a"/>'
REAL = '<testcase classname="t" name="b"><skipped message="real cases are opt-in: X=1">f:1</skipped></testcase>'
MODULE = (
    '<testcase classname="" name="tests.unit.test_langgraph_loop"><skipped message="collection skipped">'
    "('test_langgraph_loop.py', 10, \"Skipped: could not import 'langgraph': no module\")</skipped></testcase>"
)
OTHER_MODULE = MODULE.replace("test_langgraph_loop", "test_langgraph_loop_two")  # no CI step runs it
NO_DB = '<testcase classname="t" name="c"><skipped message="DDRA_TEST_DATABASE_URL not set"/></testcase>'


@pytest.mark.parametrize(
    ("cases", "flags", "code"),
    [
        (PASSED + REAL + MODULE, [], 0),
        (PASSED + NO_DB, [], 1),
        (PASSED + OTHER_MODULE, [], 1),
        (PASSED, ["--none"], 0),
        (PASSED + MODULE, ["--none"], 1),
        ("", [], 1),
    ],
)
def test_only_expected_skips_pass(tmp_path: Path, cases: str, flags: list[str], code: int) -> None:
    report = tmp_path / "tests.xml"
    report.write_text(f"<testsuites><testsuite>{cases}</testsuite></testsuites>")
    assert ci_skips.main([str(report), *flags]) == code
