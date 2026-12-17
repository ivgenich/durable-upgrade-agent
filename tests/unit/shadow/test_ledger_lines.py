"""shadow/ledger.py: a line-break character other than "\\n" inside a value never breaks the ledger."""

import json
from pathlib import Path

import pytest

from ddra.shadow import ledger


def _case(case_id: str) -> ledger.CaseRecord:
    return ledger.CaseRecord(
        case_id=case_id,
        ecosystem="npm",
        repo="o/r",
        pr=1,
        base_sha="a" * 40,
        head_sha="b" * 40,
        package="p",
        from_version="1.0.0",
        to_version="2.0.0",
        failing_checks=["__mark__"],
        licence="MIT",
        pr_url="https://github.com/o/r/pull/1",
        discovered_at="2026-12-17T00:00:00Z",
    )


BREAKS = [chr(0x2028), chr(0x2029), chr(0x85), "\x0b", "\x0c", "\x1c", "\x1d", "\x1e"]


@pytest.mark.parametrize("ch", BREAKS)
def test_dumps_writes_ascii_so_no_other_line_break_reaches_the_file(ch: str) -> None:
    line = ledger.dumps({"kind": "x", "title": f"bump a{ch}b"})
    assert line.isascii()
    assert line.count("\n") == 1
    assert line.endswith("\n")
    assert json.loads(line)["title"] == f"bump a{ch}b"


@pytest.mark.parametrize("ch", BREAKS)
def test_an_older_line_with_a_raw_break_still_reads_as_one_line(ch: str) -> None:
    text = json.dumps({"a": f"x{ch}y"}, ensure_ascii=False) + "\n" + json.dumps({"b": 1}) + "\n"
    assert ledger.lines_of(text) == [json.dumps({"a": f"x{ch}y"}, ensure_ascii=False), json.dumps({"b": 1})]


def test_lines_of_an_empty_and_an_unended_text() -> None:
    assert ledger.lines_of("") == []
    assert ledger.lines_of("a\nb") == ["a", "b"]


def test_a_published_line_with_a_raw_break_still_appends_and_reads(tmp_path: Path) -> None:
    path = tmp_path / "ledger.jsonl"
    ledger.append(path, [_case("o/r#1@aaaaaaaaaaaa")])
    # The published ledger was written before ensure_ascii=True: put a raw U+2028 inside its first line.
    published = path.read_text(encoding="utf-8").replace(
        '"__mark__"', json.dumps("a" + chr(0x2028) + "b", ensure_ascii=False)
    )
    assert chr(0x2028) in published
    path.write_text(published, encoding="utf-8")
    ledger.append(path, [_case("o/r#1@bbbbbbbbbbbb")])
    candidate = path.read_text(encoding="utf-8")
    assert candidate.startswith(published)
    assert candidate[len(published) :].isascii()
    ledger.check_append_only(published, candidate)
    assert len(ledger.read(path)) == 2
