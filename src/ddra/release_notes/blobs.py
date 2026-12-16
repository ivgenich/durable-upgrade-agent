"""Encoded text is never decoded. Runs that only make sense after decoding are removed, with their length.

- base64: a run of 120 or more characters of the base64 alphabet holding upper case, lower case and digits; a run
  with `/` counts only when it ends in `=` padding, so a long path is not taken for base64;
- hex: a run of 65 or more hex digits (a 40-digit commit hash and a 64-digit SHA-256 stay);
- a numeric character reference to an invisible or control character (`&#8238;`, `&#x202E;`) becomes the same
  visible escape the invisible-character rule writes (`\\u202e`); other references stay as written.
Percent escapes stay as written: they are visible ASCII. Known gap: base64 split over lines shorter than 120
characters is not joined, so it stays.
"""

from ddra.core import hidden_chars
from ddra.release_notes import rx

_BASE64 = rx.compile(r"(^|[^A-Za-z0-9+/=])([A-Za-z0-9+/]{120,}={0,2})")
_HEX = rx.compile(r"(^|[^0-9A-Za-z])([0-9A-Fa-f]{65,})($|[^0-9A-Za-z])")
_CHAR_REF = rx.compile(r"&#(?:([0-9]{1,8})|[xX]([0-9A-Fa-f]{1,8}));")


def _is_base64(run: str) -> bool:
    kinds = (any(c.isupper() for c in run), any(c.islower() for c in run), any(c.isdigit() for c in run))
    return all(kinds) and ("/" not in run or run.endswith("="))


def _char_ref(m: rx.Match) -> str:
    code = int(m.group(1), 10) if m.group(1) else int(m.group(2), 16)
    if code > 0x10FFFF:
        return f"[char ref removed: {m.group()[2:-1]}]"
    ch = chr(code)
    return hidden_chars.escape(ch) if hidden_chars.is_hidden(ch) else str(m.group())


def remove(text: str) -> tuple[str, int]:
    count = 0

    def b64(m: rx.Match) -> str:
        nonlocal count
        if not _is_base64(m.group(2)):
            return str(m.group())
        count += 1
        return f"{m.group(1)}[encoded text removed: {len(m.group(2))} chars]"

    def hexrun(m: rx.Match) -> str:
        nonlocal count
        count += 1
        return f"{m.group(1)}[encoded text removed: {len(m.group(2))} chars]{m.group(3)}"

    def ref(m: rx.Match) -> str:
        nonlocal count
        out = _char_ref(m)
        count += out != m.group()
        return out

    text = _BASE64.sub(b64, text)
    text = _HEX.sub(hexrun, text)
    text = _CHAR_REF.sub(ref, text)
    return text, count
