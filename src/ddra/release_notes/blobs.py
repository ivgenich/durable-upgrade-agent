"""Encoded text is never decoded. Runs that only make sense after decoding are removed, with their length.

- base64 or base64url runs of 80 or more characters (an optional `=` padding);
- hex runs of 65 or more digits (a 40-digit commit hash stays);
- three or more percent escapes in a row (`%E2%80%AE`);
- numeric character references (`&#8238;`, `&#x202E;`), which a renderer would turn into any character.
Named entities (`&amp;`) and `\\uXXXX` escapes stay as written: they are visible ASCII.
"""

import re

_RUNS = (
    re.compile(r"(?<![A-Za-z0-9+/_-])[A-Za-z0-9+/_-]{80,}={0,2}"),
    re.compile(r"(?<![0-9A-Fa-f])[0-9A-Fa-f]{65,}(?![0-9A-Fa-f])"),
    re.compile(r"(?:%[0-9A-Fa-f]{2}){3,}"),
)
_CHAR_REF = re.compile(r"&#(?:[0-9]{1,8}|[xX][0-9A-Fa-f]{1,8});")


def remove(text: str) -> tuple[str, int]:
    total = 0
    for pattern in _RUNS:
        text, n = pattern.subn(lambda m: f"[encoded text removed: {len(m.group())} chars]", text)
        total += n
    text, n = _CHAR_REF.subn("[char ref removed]", text)
    return text, total + n
