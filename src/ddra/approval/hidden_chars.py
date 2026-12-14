"""Which characters a reviewer cannot see, decided by Unicode category rather than by a hand-kept list.

Hidden: every control (Cc) other than tab and line feed; every format character (Cf: zero-width, bidi controls
such as U+061C and U+202E, soft hyphen, U+180E, U+2060-U+2064, tag characters U+E0000-U+E007F, BOM); every space
separator (Zs) other than the ASCII space (U+00A0, U+3000, ...); line and paragraph separators (Zl, Zp);
variation selectors (Mn, U+FE00-U+FE0F, U+E0100-U+E01EF) and the combining grapheme joiner; private-use,
surrogate and unassigned code points (Co, Cs, Cn); and blank letters that render as nothing but are valid in a
JavaScript identifier: the Hangul fillers U+115F, U+1160, U+3164, U+FFA0 and the braille blank U+2800.
"""

import re
import unicodedata

_HIDDEN_CATEGORIES = frozenset({"Cc", "Cf", "Zs", "Zl", "Zp", "Co", "Cs", "Cn"})
_BLANK_LETTERS = frozenset({"ᅟ", "ᅠ", "ㅤ", "ﾠ", "⠀", "͏"})
_SHOWN = frozenset({"\t", "\n", " "})
_CANDIDATE = re.compile(r"[^\t\n\x20-\x7e]")  # everything that is not plainly visible ASCII


def is_hidden(ch: str) -> bool:
    if ch in _SHOWN:
        return False
    if ch in _BLANK_LETTERS or unicodedata.category(ch) in _HIDDEN_CATEGORIES:
        return True
    return unicodedata.name(ch, "").startswith("VARIATION SELECTOR")


def escape(ch: str) -> str:
    code = ord(ch)
    return f"\\u{code:04x}" if code <= 0xFFFF else f"\\U{code:08x}"


def count(text: str) -> int:
    return sum(1 for m in _CANDIDATE.finditer(text) if is_hidden(m.group()))


def visible(text: str) -> str:
    """CRLF as LF, every hidden character as a visible `\\uXXXX` (or `\\UXXXXXXXX`) escape."""
    text = text.replace("\r\n", "\n")
    return _CANDIDATE.sub(lambda m: escape(m.group()) if is_hidden(m.group()) else m.group(), text)
