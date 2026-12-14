"""M4 round two: invisible marks inside strings, mixed-script words anywhere, `${}` code, per-character compare."""

import pytest

from ddra.approval.diff import visible
from ddra.security.diff_limits import check
from ddra.security.reasons import Reason

CYRILLIC_A, GREEK_PI, GREEK_O = chr(0x0430), chr(0x03C0), chr(0x03BF)
BASE = {"src/a.js": b"const x = 1;\n"}
# Default-ignorable combining marks (category Mn) a category test alone misses.
INVISIBLE_MARKS = [chr(c) for c in (0x17B4, 0x17B5, 0x180B, 0x180C, 0x180D, 0x180F, 0x16FE4)]


def codes(base: dict[str, bytes], patch: dict[str, bytes]) -> list[Reason]:
    return [f.code for f in check(base, patch)]


@pytest.mark.parametrize("mark", INVISIBLE_MARKS, ids=[f"U+{ord(c):04X}" for c in INVISIBLE_MARKS])
def test_an_invisible_mark_inside_a_string_is_escaped_and_flagged(mark: str) -> None:
    patch = {"src/a.js": f"const x = 1;\nconst url = 'https://a.example/{mark}x';\n".encode()}
    assert codes(BASE, patch) == [Reason.HIDDEN_CHARS]
    assert mark not in visible(patch["src/a.js"].decode())


@pytest.mark.parametrize(
    "line",
    [
        f"const host = 'p{CYRILLIC_A}ypal.com';",  # in a string
        f"// see p{CYRILLIC_A}ssword reset",  # in a comment
        f"log(`user c{GREEK_O}nfig`);",  # in template text
    ],
)
def test_a_word_mixing_latin_with_cyrillic_or_greek_is_flagged_anywhere(line: str) -> None:
    findings = check(BASE, {"src/a.js": f"const x = 1;\n{line}\n".encode()})
    assert [f.code for f in findings] == [Reason.HIDDEN_CHARS]
    assert "mixes Latin" in findings[0].detail


def test_a_lookalike_inside_a_template_expression_is_code() -> None:
    patch = {"src/a.js": f"const x = 1;\nconst s = `${{p{CYRILLIC_A}ss}}`;\n".encode()}
    findings = check(BASE, patch)
    assert [f.code for f in findings] == [Reason.HIDDEN_CHARS]
    assert "non-ASCII characters in code" in findings[0].detail


def test_lookalikes_are_compared_per_character_not_by_count() -> None:
    base = {"src/a.js": f"const {GREEK_PI} = 3.14;\n".encode()}
    patch = {"src/a.js": f"const r = 3.14;\nconst p{CYRILLIC_A}ss = 1;\n".encode()}  # one pi out, one Cyrillic a in
    assert codes(base, patch) == [Reason.HIDDEN_CHARS]


def test_whole_words_in_one_script_stay_ordinary() -> None:
    russian = "".join(map(chr, (0x043F, 0x0440, 0x0438, 0x0432, 0x0435, 0x0442)))
    greek = "".join(map(chr, (0x03BA, 0x03B1, 0x03BB, 0x03B7, 0x03BC, 0x03AD, 0x03C1, 0x03B1)))
    accented = "caf" + chr(0xE9) + " na" + chr(0xEF) + "ve"
    patch = {"src/a.js": f"const x = 1;\nconst m = ['{russian}', '{greek}', '{accented}']; // {russian} ok\n".encode()}
    assert codes(BASE, patch) == []
