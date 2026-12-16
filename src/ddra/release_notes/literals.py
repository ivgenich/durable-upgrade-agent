"""A JavaScript literal (strings, numbers, true, false, null, arrays and objects of them) as a JSON value.

Anything else (an identifier, `undefined`, a template with `${}`, a regex, NaN, Infinity, a function) is refused:
text from the notes becomes data the probe passes to a function, never code.
"""

import json
from typing import Any

from ddra.security.js_literals import canonical

JsonValue = Any


class NotLiteralError(ValueError):
    """The text is not a plain literal."""


def _no_constant(name: str) -> None:
    raise NotLiteralError(name)


def parse(text: str) -> JsonValue:
    try:
        return json.loads(canonical(text), parse_constant=_no_constant)
    except (json.JSONDecodeError, RecursionError, OverflowError, ValueError) as exc:
        raise NotLiteralError(text[:80]) from exc


def dumps(value: JsonValue) -> str:
    """One spelling per value, so two results compare by what they mean."""
    return json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
