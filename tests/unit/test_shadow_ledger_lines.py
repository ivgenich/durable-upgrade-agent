"""shadow/ledger.py: a line-break character other than "\\n" inside a value never breaks the ledger."""

import json
from pathlib import Path

import pytest

from ddra.shadow import ledger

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


def test_check_append_only_accepts_a_raw_break_inside_a_published_line(tmp_path: Path) -> None:
    published = json.dumps({"x": chr(0x2028)}, ensure_ascii=False) + "\n"
    with pytest.raises(ledger.LedgerError) as info:
        ledger.check_append_only(published, published + "{}\n")
    assert "not JSON" not in str(info.value)  # it is judged as records, not split mid-string
