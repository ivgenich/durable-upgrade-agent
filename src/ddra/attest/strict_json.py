"""JSON from an untrusted file: no repeated key, no NaN, no lone surrogate, bounded in size. What is read is one value
with one meaning, whatever other parser reads the same bytes."""

import json
from typing import Any, NoReturn


class JsonError(ValueError):
    """The text is not JSON we accept. The message is safe to print."""


def _pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise JsonError(f"the key {shown(key)} is there twice")
        out[key] = value
    return out


def _constant(name: str) -> NoReturn:
    raise JsonError(f"{name} is not JSON")


def loads(data: bytes, max_bytes: int) -> Any:
    if len(data) > max_bytes:
        raise JsonError(f"larger than {max_bytes} bytes")
    try:
        text = data.decode("utf-8")
        value = json.loads(text, object_pairs_hook=_pairs, parse_constant=_constant)
        # An escape such as \ud800 parses, but is no character: nothing we compare or print may hold one.
        json.dumps(value, ensure_ascii=False).encode("utf-8")
    except JsonError:
        raise
    except UnicodeError:
        raise JsonError("not valid UTF-8 text") from None
    except RecursionError:
        raise JsonError("nested too deep") from None
    except ValueError:  # JSONDecodeError, and an integer with thousands of digits
        raise JsonError("not valid JSON") from None
    return value


def shown(text: str, limit: int = 200) -> str:
    """Untrusted text for a terminal: quoted, ASCII only, cut."""
    quoted = json.dumps(text)
    return quoted if len(quoted) <= limit else quoted[:limit] + '..."'
