import pytest

from ddra.approval.diff import MAX_CHARS, cap, full_diff, visible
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


# Missed by the old hand-kept list: Hangul fillers and braille blank (valid JS identifier characters), a bidi mark,
# soft hyphen, Mongolian vowel separator, invisible operators, variation selectors, tag characters, odd spaces.
MORE_HIDDEN = [
    chr(c)
    for c in (
        0x3164, 0x115F, 0x1160, 0xFFA0, 0x2800, 0x061C, 0x00AD, 0x180E, 0x200B, 0x200F, 0x2060, 0x2064, 0xFE00,
        0xFE0F, 0xE0001, 0xE0061, 0xE007F, 0xE0100, 0x00A0, 0x3000, 0x2007, 0x202F, 0x2066, 0x2069, 0x85,
    )
]  # fmt: skip
CYRILLIC_A, GREEK_O, FULLWIDTH_SEMI, GREEK_ALPHA = chr(0x0430), chr(0x03BF), chr(0xFF1B), chr(0x0391)


@pytest.mark.parametrize("char", MORE_HIDDEN, ids=[f"U+{ord(c):04X}" for c in MORE_HIDDEN])
def test_every_invisible_character_is_escaped_and_needs_a_human(char: str) -> None:
    base = {"src/a.js": b"const { a } = req.query;\n"}
    patch = {"src/a.js": f"const {{ a,{char}}} = req.query;\n".encode()}
    assert Reason.HIDDEN_CHARS in codes(base, patch)
    shown = visible(patch["src/a.js"].decode())
    assert char not in shown
    assert f"{ord(char):04x}" in shown


@pytest.mark.parametrize(
    "line",
    [
        f"const p{CYRILLIC_A}ssword = 1;",
        f"if (c{GREEK_O}nfig) run();",
        f"f(x){FULLWIDTH_SEMI}",
        f"const {GREEK_ALPHA} = 1;",
    ],
    ids=["cyrillic-a", "greek-o", "fullwidth-semicolon", "greek-capital-alpha"],
)
def test_lookalike_letters_in_code_need_a_human_and_are_named(line: str) -> None:
    findings = check({"src/a.js": b"const x = 1;\n"}, {"src/a.js": f"const x = 1;\n{line}\n".encode()})
    assert [f.code for f in findings] == [Reason.HIDDEN_CHARS]
    assert "non-ASCII characters in code" in findings[0].detail
    assert all(f"{ord(ch):04x}" in findings[0].detail for ch in line if not ch.isascii())


def test_non_ascii_text_in_strings_and_comments_or_markdown_is_ordinary() -> None:
    accented = "caf" + chr(0xE9)
    russian = "".join(map(chr, (0x043F, 0x0440, 0x0438, 0x0432, 0x0435, 0x0442)))
    base = {"src/a.js": b"const x = 1;\n", "README.md": b"# x\n"}
    patch = {
        "src/a.js": f"const x = 1;\nconst m = '{accented} {russian}'; // {accented}\n".encode(),
        "README.md": f"# x {accented}\n".encode(),
    }
    assert codes(base, patch) == []


def test_lookalike_already_in_the_file_is_not_flagged() -> None:
    base = {"src/a.js": f"const p{CYRILLIC_A}ss = 1;\nf();\n".encode()}
    assert codes(base, {"src/a.js": f"const p{CYRILLIC_A}ss = 1;\ng();\n".encode()}) == []


def test_code_pushed_off_screen_by_blanks_needs_a_human() -> None:
    line = b"const ok = 1;" + b" " * 120 + b"require('fs');\n"  # 147 chars: under the length limit
    assert codes({"src/a.js": b"const ok = 1;\n"}, {"src/a.js": line}) == [Reason.LONG_LINE]


def test_code_pushed_off_screen_by_many_shorter_blank_runs_needs_a_human() -> None:
    line = b"ok();" + (b" " * 39 + b";") * 6 + b" steal();\n"  # 254 chars + newline; no run reaches 40
    assert len(line) == 255
    assert codes({"src/a.js": b"ok();\n"}, {"src/a.js": line}) == [Reason.LONG_LINE]
    prose = b"const s = '" + b"a long sentence with single spaces " * 7 + b"';\n"  # ~250 chars, single spaces
    assert codes({"src/a.js": b"x\n"}, {"src/a.js": prose}) == []


def test_a_line_over_300_characters_needs_a_human_and_aligned_code_does_not() -> None:
    assert codes({"src/a.js": b"x\n"}, {"src/a.js": b"x\nconst s = '" + b"a" * 300 + b"';\n"}) == [Reason.LONG_LINE]
    aligned = b"const a   = 1;   // one\nconst bcd = 2;   // two\n"
    assert codes({"src/a.js": b"x\n"}, {"src/a.js": aligned}) == []
