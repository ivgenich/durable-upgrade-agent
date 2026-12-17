"""core/text_lines.py, and the diff writer and applier that use it: only "\\n" ends a line."""

import pytest

from ddra.bench import fingerprint
from ddra.bench.ablation import recheck
from ddra.core import text_lines

BREAKS = ["\r", "\x0b", "\x0c", "\x1c", "\x85", chr(0x2028), chr(0x2029)]


def test_keepends() -> None:
    assert text_lines.keepends("") == []
    assert text_lines.keepends("a\nb\n") == ["a\n", "b\n"]
    assert text_lines.keepends("a\nb") == ["a\n", "b"]
    assert text_lines.keepends("a\x0cb\n") == ["a\x0cb\n"]


@pytest.mark.parametrize("ch", BREAKS)
def test_a_diff_over_a_line_with_another_break_applies_back(ch: str) -> None:
    base = {"src/x.py": f"one\ntwo{ch}still two\nthree\n".encode()}
    patch = {"src/x.py": f"one\ntwo{ch}still two\nTHREE\n".encode()}
    diff = fingerprint.unified(base, patch)
    assert recheck.apply_unified(base, diff) == patch
