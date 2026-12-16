"""One spelling per JavaScript literal value, so two expected sides compare by what they mean (expected_values.py).

`canonical` takes the text of a literal expected side (strings, numbers, constants, arrays and objects of them, with
whitespace and comments outside strings already removed) and writes every string as JSON, every number in plain
decimal, every bare object key as a string, and drops trailing commas. `'x'` and `"x"` and `` `x` `` give `"x"`;
`1_000`, `1000`, `1e3` and `0x3e8` give `1000`. A string it cannot decode (a template with `${}`, a bad escape) keeps
its own spelling, so the worst case is the old comparison by text.
"""

import json
import re

_IDENT = re.compile(r"[A-Za-z_$][\w$]*")
_RADIX = re.compile(r"0([xXoObB])([0-9a-fA-F_]+)(n?)")
_DECIMAL = re.compile(r"(?:\d[\d_]*(?:\.[\d_]*)?|\.\d[\d_]*)(?:[eE][+-]?\d[\d_]*)?(n?)")
_SIMPLE_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "b": "\b", "f": "\f", "v": "\v", "0": "\0"}
_BASES = {"x": 16, "o": 8, "b": 2}
MAX_SAFE = 2**53


def canonical(text: str) -> str:
    out: list[str] = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c in "'\"`":
            end = _string_end(text, i)
            if end is None:
                return text
            raw = text[i : end + 1]
            value = _decode(raw[1:-1], template=c == "`")
            out.append(raw if value is None else json.dumps(value))
            i = end + 1
        elif m := _IDENT.match(text, i):
            word = m.group()
            is_key = m.end() < n and text[m.end()] == ":" and _in_object(out)
            out.append(json.dumps(word) if is_key else word)
            i = m.end()
        elif (m := _RADIX.match(text, i)) or (m := _DECIMAL.match(text, i)):
            out.append(_number(m.group()))
            i = m.end()
        elif c in "]}" and out and out[-1] == ",":
            out[-1] = c  # a trailing comma means nothing
            i += 1
        else:
            out.append(c)
            i += 1
    return "".join(out)


def _in_object(out: list[str]) -> bool:
    """The last unclosed bracket written so far is `{` (a key position, not a ternary's `:`)."""
    depth = 0
    for tok in reversed(out):
        if tok in ")]}":
            depth += 1
        elif tok in "([{":
            if depth == 0:
                return tok == "{"
            depth -= 1
    return False


def _string_end(text: str, start: int) -> int | None:
    quote, j = text[start], start + 1
    while j < len(text):
        if text[j] == "\\":
            j += 2
            continue
        if text[j] == quote:
            return j
        j += 1
    return None


def _decode(body: str, *, template: bool) -> str | None:
    """The string's value, or None when it holds a substitution or an escape we do not read."""
    if template and "${" in body:
        return None
    out: list[str] = []
    i = 0
    while i < len(body):
        ch = body[i]
        if ch != "\\":
            out.append(ch)
            i += 1
            continue
        if i + 1 >= len(body):
            return None
        e = body[i + 1]
        if e in _SIMPLE_ESCAPES and not (e == "0" and i + 2 < len(body) and body[i + 2].isdigit()):
            out.append(_SIMPLE_ESCAPES[e])
            i += 2
        elif e == "x" and re.fullmatch(r"[0-9a-fA-F]{2}", body[i + 2 : i + 4]):
            out.append(chr(int(body[i + 2 : i + 4], 16)))
            i += 4
        elif e == "u" and body[i + 2 : i + 3] == "{":
            close = body.find("}", i + 3)
            digits = body[i + 3 : close] if close > 0 else ""
            if not re.fullmatch(r"[0-9a-fA-F]{1,6}", digits) or int(digits, 16) > 0x10FFFF:
                return None
            out.append(chr(int(digits, 16)))
            i = close + 1
        elif e == "u" and re.fullmatch(r"[0-9a-fA-F]{4}", body[i + 2 : i + 6]):
            out.append(chr(int(body[i + 2 : i + 6], 16)))
            i += 6
        elif e == "\n":  # a line continuation
            i += 2
        elif e.isdigit() or e in "xu":  # legacy octal, or a malformed escape: keep the spelling
            return None
        else:
            out.append(e)
            i += 2
    return "".join(out)


def _number(raw: str) -> str:
    try:
        return _number_text(raw)
    except ValueError, OverflowError:  # a radix or decimal integer too long for a float or for int()
        return raw


def _number_text(raw: str) -> str:
    digits = raw.replace("_", "")
    bigint = digits.endswith("n")
    digits = digits.removesuffix("n")
    if digits[:2].lower() in ("0x", "0o", "0b"):
        value: int | float = int(digits[2:], _BASES[digits[1].lower()])
    elif re.fullmatch(r"\d+", digits) and not (len(digits) > 1 and digits.startswith("0")):
        value = int(digits)
    elif re.fullmatch(r"\d+", digits):
        return raw  # a legacy octal (`017`): keep the spelling
    else:
        value = float(digits)
    if bigint:
        return f"{int(value)}n"
    if isinstance(value, float) and value.is_integer() and abs(value) < MAX_SAFE:
        value = int(value)
    if isinstance(value, int) and abs(value) >= MAX_SAFE:
        return repr(float(value))  # JavaScript numbers are doubles: 2**53 + 1 reads as 2**53
    return repr(value)
