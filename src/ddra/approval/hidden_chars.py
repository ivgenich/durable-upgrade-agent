"""Which characters a reviewer cannot see, decided by Unicode category rather than by a hand-kept list.

Hidden: every control (Cc) other than tab and line feed; every format character (Cf: zero-width, bidi controls
such as U+061C and U+202E, soft hyphen, U+180E, U+2060-U+2064, tag characters U+E0000-U+E007F, BOM); every space
separator (Zs) other than the ASCII space (U+00A0, U+3000, ...); line and paragraph separators (Zl, Zp);
the combining grapheme joiner; private-use,
surrogate and unassigned code points (Co, Cs, Cn); and blank letters that render as nothing but are valid in a
JavaScript identifier: the Hangul fillers U+115F, U+1160, U+3164, U+FFA0, the braille blank U+2800 and the Khitan
filler U+16FE4. Also every Default_Ignorable_Code_Point (Unicode's own list of characters that render as nothing
when unsupported), which adds the invisible combining marks (Mn) a category test misses: U+17B4/U+17B5, the
Mongolian free variation selectors U+180B-U+180F, U+FE00-U+FE0F and U+E0100-U+E01EF.
"""

import re
import unicodedata

_HIDDEN_CATEGORIES = frozenset({"Cc", "Cf", "Zs", "Zl", "Zp", "Co", "Cs", "Cn"})
_BLANK_LETTERS = frozenset(map(chr, (0x115F, 0x1160, 0x3164, 0xFFA0, 0x2800, 0x034F, 0x16FE4)))
# Default_Ignorable_Code_Point (Unicode 16 DerivedCoreProperties.txt), as inclusive ranges.
_DEFAULT_IGNORABLE = (
    (0x00AD, 0x00AD), (0x034F, 0x034F), (0x061C, 0x061C), (0x115F, 0x1160), (0x17B4, 0x17B5), (0x180B, 0x180F),
    (0x200B, 0x200F), (0x202A, 0x202E), (0x2060, 0x206F), (0x3164, 0x3164), (0xFE00, 0xFE0F), (0xFEFF, 0xFEFF),
    (0xFFA0, 0xFFA0), (0xFFF0, 0xFFF8), (0x1BCA0, 0x1BCA3), (0x1D173, 0x1D17A), (0xE0000, 0xE0FFF),
)  # fmt: skip
_SHOWN = frozenset({"\t", "\n", " "})
_CANDIDATE = re.compile(r"[^\t\n\x20-\x7e]")  # everything that is not plainly visible ASCII


def is_hidden(ch: str) -> bool:
    if ch in _SHOWN:
        return False
    if ch in _BLANK_LETTERS or unicodedata.category(ch) in _HIDDEN_CATEGORIES:
        return True
    code = ord(ch)
    return any(low <= code <= high for low, high in _DEFAULT_IGNORABLE)


def escape(ch: str) -> str:
    code = ord(ch)
    return f"\\u{code:04x}" if code <= 0xFFFF else f"\\U{code:08x}"


def count(text: str) -> int:
    return sum(1 for m in _CANDIDATE.finditer(text) if is_hidden(m.group()))


def visible(text: str) -> str:
    """CRLF as LF, every hidden character as a visible `\\uXXXX` (or `\\UXXXXXXXX`) escape."""
    text = text.replace("\r\n", "\n")
    return _CANDIDATE.sub(lambda m: escape(m.group()) if is_hidden(m.group()) else m.group(), text)
