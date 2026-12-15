import json
from pathlib import Path

from tests.faults.summary import summarise

JUNIT = """<?xml version="1.0"?><testsuites><testsuite>
<testcase classname="tests.faults.test_pr_kill" name="test_pr_run_survives_kill[None-rep0]"/>
<testcase classname="tests.faults.test_pr_kill" name="test_pr_run_survives_kill[None-rep1]"/>
<testcase classname="tests.faults.test_pr_kill" name="test_pr_run_survives_kill[pr.waiting_ci-rep0]"/>
<testcase classname="tests.faults.test_pr_kill" name="test_pr_run_survives_kill[pr.waiting_ci-rep1]">
<failure/></testcase>
<testcase classname="tests.faults.test_publish_kill" name="test_kill_while_the_commit_response_hangs[rep0]"/>
<testcase classname="tests.faults.test_publish_kill" name="test_kill_while_the_commit_response_hangs[rep1]"/>
</testsuite></testsuites>"""


def test_summary_counts_cases_repeats_and_duplicates(tmp_path: Path) -> None:
    junit = tmp_path / "k.xml"
    junit.write_text(JUNIT)
    log = tmp_path / "w.jsonl"
    rows = [{"test": f"t{i}", "commits": 1, "comments": 1, "duplicate_writes": 0} for i in range(5)]
    log.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    s = summarise(junit, log)
    assert (s["cases"], s["repeats"], s["tests"], s["passed"], s["failed"]) == (3, 2, 6, 5, 1)
    assert s["duplicate_writes"] == 0
    assert s["failed_tests"] == ["tests.faults.test_pr_kill::test_pr_run_survives_kill[pr.waiting_ci-rep1]"]
    assert s["ok"] is False


def test_a_duplicate_write_fails_the_summary(tmp_path: Path) -> None:
    junit = tmp_path / "k.xml"
    junit.write_text(JUNIT.replace("<failure/>", ""))
    log = tmp_path / "w.jsonl"
    log.write_text(json.dumps({"test": "t", "commits": 2, "comments": 1, "duplicate_writes": 1}) + "\n")
    s = summarise(junit, log)
    assert (s["failed"], s["duplicate_writes"], s["ok"]) == (0, 1, False)


def test_the_repeat_id_may_come_first(tmp_path: Path) -> None:
    # pytest's own order on the publish tests: [rep0-publish.after_intent]
    junit = tmp_path / "k.xml"
    rows = "".join(
        f'<testcase classname="tests.faults.test_publish_kill" name="test_kill[rep{r}-publish.{p}]"/>'
        for r in range(3)
        for p in ("before_write", "after_intent")
    )
    junit.write_text(f'<testsuites><testsuite name="pytest">{rows}</testsuite></testsuites>')
    s = summarise(junit, None)
    assert (s["cases"], s["repeats"], s["tests"]) == (2, 3, 6)


def test_controls_kills_and_write_runs_are_counted_apart(tmp_path: Path) -> None:
    junit = tmp_path / "k.xml"
    junit.write_text(JUNIT.replace("<failure/>", ""))
    log = tmp_path / "w.jsonl"
    rows = [
        {"test": "tests/faults/test_pr_kill.py::test_pr_run_survives_kill[None-rep0]", "commits": 1, "comments": 1},
        {"test": "tests/faults/test_pr_kill.py::test_pr_run_survives_kill[pr.waiting_ci-rep0]", "commits": 1},
        {"test": "tests/faults/test_publish_kill.py::test_kill_while_the_commit_response_hangs[rep0]", "commits": 1},
    ]
    log.write_text("\n".join(json.dumps({"comments": 0, **r, "duplicate_writes": 0}) for r in rows) + "\n")
    s = summarise(junit, log)
    assert (s["tests"], s["kill_runs"], s["control_runs"], s["kill_write_runs"]) == (6, 4, 2, 2)
    assert s["application_version"].startswith("ddra-")
    assert s["commit"].startswith(("git:", "sha256:"))
