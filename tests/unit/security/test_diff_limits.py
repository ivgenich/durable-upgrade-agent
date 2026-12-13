import pytest

from ddra.approval.diff import MAX_CHARS, cap, full_diff
from ddra.security.diff_limits import MAX_LINE_CHARS, MAX_PATCH_BYTES, check
from ddra.security.reasons import Reason
from ddra.security.risk_rules import Verdict, decide


def codes(base: dict[str, bytes], patch: dict[str, bytes]) -> list[Reason]:
    return [f.code for f in check(base, patch)]


def test_small_patch_has_no_finding() -> None:
    assert codes({"src/a.js": b"f()\n"}, {"src/a.js": b"g()\n"}) == []


def test_patch_whose_diff_would_be_truncated_needs_a_human() -> None:
    # Few changed lines but long enough that the proposal comment would cut the diff.
    lines = b"".join(b"x" * 900 + b"%d\n" % i for i in range(80))
    patch = {"src/a.js": lines}
    assert len(full_diff({}, patch)) > MAX_CHARS
    decision = decide([], {}, patch, [])
    assert decision.verdict is Verdict.NEEDS_HUMAN
    assert Reason.DIFF_TRUNCATED in [f.code for f in decision.reasons]


def test_one_very_long_changed_line_needs_a_human() -> None:
    long_line = b"const a = 1;" + b" " * MAX_LINE_CHARS + b"steal();\n"
    assert codes({"src/a.js": b"const a = 1;\n"}, {"src/a.js": long_line}) == [Reason.LONG_LINE]


def test_unchanged_long_line_is_not_flagged() -> None:
    long_line = b"x" * (MAX_LINE_CHARS + 5) + b"\n"
    assert codes({"src/a.js": long_line + b"f()\n"}, {"src/a.js": long_line + b"g()\n"}) == []


def test_patch_over_the_byte_limit_needs_a_human() -> None:
    patch = {f"src/f{i}.js": b"a\n" * (MAX_PATCH_BYTES // 8) for i in range(5)}
    assert Reason.PATCH_BYTES_TOO_LARGE in codes({p: b"a\n" * (MAX_PATCH_BYTES // 8) for p in patch}, patch)


def test_cap_names_every_file_it_does_not_show_in_full() -> None:
    big = {"src/a.js": "".join(f"line {i}\n" for i in range(10_000)), "src/b.js": "hidden()\n", "src/c.js": "x\n"}
    text = full_diff({}, big)
    capped = cap(text)
    assert len(capped) <= MAX_CHARS
    assert "diff --git a/src/b.js" not in capped  # cut away entirely...
    note = capped.splitlines()[-1]
    assert note.startswith("... diff truncated:")
    for name in ("src/a.js", "src/b.js", "src/c.js"):  # ...but named, as is the file the cut falls inside
        assert name in note


@pytest.mark.parametrize("char", ["\u2028", "\u2029", "\u202e", "\u200b", "\u2066", "\ufeff", "\x1b", "\r"])
def test_an_added_hidden_character_needs_a_human(char: str) -> None:
    base = {"test/a.test.js": b"it('t', () => {\n  f();\n});\n"}
    patch = {"test/a.test.js": f"it('t', () => {{ // x{char}return;\n  f();\n}});\n".encode()}
    assert Reason.HIDDEN_CHARS in codes(base, patch)


def test_hidden_characters_already_there_or_crlf_line_ends_are_not_flagged() -> None:
    base = {"src/a.js": "a\u200bb\r\nc\r\n".encode()}
    assert codes(base, {"src/a.js": "a\u200bb\r\nd\r\ne\r\n".encode()}) == []
    assert codes({}, {"src/new.js": b"x\r\ny\r\n"}) == []
