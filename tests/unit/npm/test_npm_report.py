"""Reading our npm report into outcomes (verification.npm_report). The live tests feed it real reports."""

import json

import pytest

from ddra.verification import npm_report
from ddra.verification.npm_report import RUNNER_MADE
from ddra.verification.outcomes import RUNNER_KEY

SEP = " \u203a "


def report(tests: object, **fields: object) -> str:
    return json.dumps({"format": "ddra-npm-report", "version": 1, "runner": "jest", "tests": tests} | fields)


def item(file: str, titles: list[str], state: str, kind: str = "test", project: str = "") -> dict[str, object]:
    return {"kind": kind, "project": project, "file": file, "titles": titles, "state": state}


def test_ids_and_states() -> None:
    data = report(
        [
            item("a.test.js", ["top"], "passed"),
            item("a.test.js", ["outer", "inner", "deep"], "failed"),
            item("a.test.js", ["skip"], "skipped"),
            item("a.test.js", ["s", '"before all" hook for "x"'], "error", kind="runner"),
            item("b.test.js", [], "collect_error", kind="runner"),
            item("b.test.js", ["t"], "passed", project="unit"),
        ]
    )
    assert npm_report.parse(data) == {
        "a.test.js::top": "passed",
        f"a.test.js::outer{SEP}inner{SEP}deep": "failed",
        "a.test.js::skip": "skipped",
        f'{RUNNER_MADE}a.test.js::s{SEP}"before all" hook for "x"': "error",
        f"{RUNNER_MADE}b.test.js": "collect_error",
        "[unit] b.test.js::t": "passed",
    }


def test_repeats_get_a_number_in_report_order() -> None:
    same = ["d", "same"]
    data = report([item("a.js", same, "passed"), item("a.js", same, "failed"), item("a.js", same, "skipped"),
                   item("b.js", same, "passed"), item("a.js", same, "passed", project="p")])  # fmt: skip
    assert npm_report.parse(data) == {
        f"a.js::d{SEP}same": "passed",
        f"a.js::d{SEP}same#2": "failed",
        f"a.js::d{SEP}same#3": "skipped",
        f"b.js::d{SEP}same": "passed",
        f"[p] a.js::d{SEP}same": "passed",
    }


@pytest.mark.parametrize(
    ("one", "other"),
    [
        (item("a.js", [f"x{SEP}y"], "passed"), item("a.js", ["x", "y"], "failed")),
        (item("a.js", ["x\\", "y"], "passed"), item("a.js", [f"x\\{SEP}y"], "failed")),
        (item("[p] a.js", ["t"], "passed"), item("a.js", ["t"], "failed", project="p")),
        (item("a.js", ["t"], "passed", project="p] a"), item("a.js", ["t"], "failed", project="p")),
    ],
)
def test_escaping_keeps_different_paths_apart(one: dict[str, object], other: dict[str, object]) -> None:
    parsed = npm_report.parse(report([one, other]))
    assert parsed is not None
    assert sorted(parsed.values()) == ["failed", "passed"]


def test_bytes_and_empty() -> None:
    assert npm_report.parse(report([]).encode()) == {}


def test_runner_made() -> None:
    assert npm_report.runner_made(RUNNER_MADE + "a.js")
    assert not npm_report.runner_made("a.js::t")


@pytest.mark.parametrize(
    "data",
    [
        "",
        "not json",
        "[]",
        "[" * 100_000,  # RecursionError in the JSON reader
        report([], format="other"),
        report([], version=2),
        report([], version=True),
        report([], version=1.0),
        report([], runner="ava"),
        report({}),
        report(["x"]),
        report([item("a.js", ["t"], "xfailed")]),
        report([item("a.js", ["t"], "PASSED")]),
        report([item("a.js", ["t"], "collect_error")]),  # a test is never a collect error
        report([item("a.js", ["t"], "passed", kind="runner")]),  # a runner-made entry never passes
        report([item("a.js", ["t"], "passed", kind="other")]),
        report([{"project": "", "file": "a.js", "titles": ["t"], "state": "passed"}]),
        report([item("a.js", ["t"], "passed", project=None)]),  # type: ignore[arg-type]
        report([item("a.js", "t", "passed")]),  # type: ignore[arg-type]
        report([item("a.js", [1], "passed")]),  # type: ignore[list-item]
        report([{"kind": "test", "project": "", "titles": ["t"], "state": "passed"}]),
        report([item(RUNNER_KEY, [], "passed")]),
        report([item("ddra:runner-made:a.js", ["t"], "passed")]),
        report([item("a.js", ["x"], "passed"), item("a.js", ["x"], "passed"), item("a.js", ["x#2"], "passed")]),
    ],
)
def test_not_well_formed_is_no_report(data: str) -> None:
    assert npm_report.parse(data) is None


def test_size_cap() -> None:
    big = report([item("a.js", ["t" * 1000], "passed")] * (npm_report.MAX_REPORT_BYTES // 1000 + 1))
    assert len(big) > npm_report.MAX_REPORT_BYTES
    assert npm_report.parse(big) is None
