"""Reading our npm report into outcomes (verification.npm_report). The live tests feed it real reports."""

import json

import pytest

from ddra.verification import npm_report
from ddra.verification.outcomes import RUNNER_KEY


def report(tests: object, **fields: object) -> str:
    return json.dumps({"format": "ddra-npm-report", "version": 1, "runner": "jest", "tests": tests} | fields)


def item(file: str, titles: list[str], state: str) -> dict[str, object]:
    return {"file": file, "titles": titles, "state": state}


def test_ids_and_states() -> None:
    data = report(
        [
            item("a.test.js", ["top"], "passed"),
            item("a.test.js", ["outer", "inner", "deep"], "failed"),
            item("a.test.js", ["skip"], "skipped"),
            item("a.test.js", ["s", '"before all" hook for "x"'], "error"),
            item("b.test.js", [], "collect_error"),
        ]
    )
    assert npm_report.parse(data) == {
        "a.test.js::top": "passed",
        "a.test.js::outer \u203a inner \u203a deep": "failed",
        "a.test.js::skip": "skipped",
        'a.test.js::s \u203a "before all" hook for "x"': "error",
        "b.test.js": "collect_error",
    }


def test_repeats_get_a_number_in_report_order() -> None:
    same = ["d", "same"]
    data = report([item("a.js", same, "passed"), item("a.js", same, "failed"), item("a.js", same, "skipped"),
                   item("b.js", same, "passed")])  # fmt: skip
    assert npm_report.parse(data) == {"a.js::d \u203a same": "passed", "a.js::d \u203a same#2": "failed",
                                      "a.js::d \u203a same#3": "skipped", "b.js::d \u203a same": "passed"}  # fmt: skip


def test_bytes_and_empty() -> None:
    assert npm_report.parse(report([]).encode()) == {}


@pytest.mark.parametrize(
    "data",
    [
        "",
        "not json",
        "[]",
        report([], format="other"),
        report([], version=2),
        report([], runner="ava"),
        report({}),
        report(["x"]),
        report([item("a.js", ["t"], "xfailed")]),
        report([item("a.js", ["t"], "PASSED")]),
        report([item("a.js", "t", "passed")]),  # type: ignore[arg-type]
        report([item("a.js", [1], "passed")]),  # type: ignore[list-item]
        report([{"titles": ["t"], "state": "passed"}]),
        report([item(RUNNER_KEY, [], "passed")]),
        report([item("a.js", ["x"], "passed"), item("a.js", ["x"], "passed"), item("a.js", ["x#2"], "passed")]),
    ],
)
def test_not_well_formed_is_no_report(data: str) -> None:
    assert npm_report.parse(data) is None
