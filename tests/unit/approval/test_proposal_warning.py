"""The expected-value warning sits at the top of the proposal, names files and lines, and is our own text."""

from ddra.approval import proposal
from ddra.approval.proposal_warning import block
from ddra.verification.warnings import split

SHA = "ab" * 32
WHERE = [{"code": "expected_value_changed", "path": "test/a.test.js", "lines": [3, 12]}]


def test_the_warning_comes_before_the_hash_and_the_approve_line() -> None:
    body = proposal.render("r1", SHA, "diff --git a/x b/x\n", warnings=WHERE)
    lines = body.splitlines()
    assert lines[0] == proposal.marker("r1", SHA)  # the marker stays first
    warn, hash_at, approve = (body.index("[!WARNING]"), body.index("`patch_sha256`"), body.index("/ddra approve"))
    assert warn < hash_at < approve
    assert "> - `test/a.test.js` lines 3, 12" in lines
    assert f"    /ddra approve {SHA[:12]}" in lines  # the approve-by-hash line is unchanged


def test_no_warning_no_block() -> None:
    assert "[!WARNING]" not in proposal.render("r1", SHA, "d\n")
    assert "[!WARNING]" not in proposal.render("r1", SHA, "d\n", warnings=[])


def test_a_hostile_path_stays_inline_code() -> None:
    [line] = [x for x in block([{"path": "a`b\n<img src=x>.js", "lines": [1]}]) if x.startswith("> - ")]
    assert line == "> - `` a`b <img src=x>.js `` line 1"


def test_long_lists_are_counted() -> None:
    many = [{"path": f"t{i}.js", "lines": list(range(1, 14))} for i in range(12)]
    out = block(many)
    assert "> - and 2 more files" in out
    assert any(x.endswith("lines 1, 2, 3, 4, 5, 6, 7, 8, 9, 10 and 3 more") for x in out)


def test_only_approve_first_turns_the_finding_into_a_warning() -> None:
    findings = ["expected_value_changed", "empty_catch_added"]
    assert split(findings, WHERE, "auto") == (findings, [])
    assert split(findings, WHERE, "approve_first") == (["empty_catch_added"], WHERE)


def test_each_kind_gets_its_own_alert() -> None:
    out = block([*WHERE, {"code": "untouched_importer", "path": "src/b.js", "lines": []}])
    assert out.count("> [!WARNING]") == 2
    assert "> - `src/b.js`" in out  # no line numbers for a whole file
    assert any("were left as they are" in x for x in out)


def test_warnings_that_lean_on_the_test_report_say_it_can_be_forged() -> None:
    for code in ("test_skip_added", "test_file_deleted", "process_exit_added"):
        text = "\n".join(block([{"code": code, "path": "tests/test_a.py", "lines": [1]}]))
        assert "The test report can be forged by test code: check the diff, not only the report." in text


def test_the_only_tests_note_is_above_the_hash() -> None:
    note = [{"code": "patch_edits_only_tests", "path": "src/test/a.ts", "lines": []}]
    body = proposal.render("r1", SHA, "diff --git a/x b/x\n", warnings=note)
    assert body.index("This patch edits only files that look like tests, by folder or name.") < body.index(
        "`patch_sha256`"
    )
    assert "> - `src/test/a.ts`" in body
