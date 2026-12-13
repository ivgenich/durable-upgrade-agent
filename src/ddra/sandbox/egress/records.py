"""The proxy's log, read back on the host: one record per request it saw.

The log is written by our own program, but the host names in it come from whatever asked the proxy, so every
field is type-checked and anything that is not a well-formed request record is skipped.
"""

import json
from dataclasses import dataclass

MAX_RECORDS = 20_000


@dataclass(frozen=True)
class EgressRecord:
    time: str
    host: str
    port: int
    allowed: bool
    bytes: int
    reason: str | None = None


def parse_log(text: str, *, max_records: int = MAX_RECORDS) -> tuple[EgressRecord, ...]:
    """The request records in the proxy's stdout, in order, at most `max_records` of them."""
    found: list[EgressRecord] = []
    for line in text.splitlines():
        record = _record(line)
        if record is not None:
            found.append(record)
            if len(found) >= max_records:
                break
    return tuple(found)


def _record(line: str) -> EgressRecord | None:
    try:
        data = json.loads(line)
    except ValueError:
        return None
    if not isinstance(data, dict) or data.get("event") != "request":
        return None
    time, host, port, allowed, moved = (data.get(k) for k in ("time", "host", "port", "allowed", "bytes"))
    reason = data.get("reason")
    if not (isinstance(time, str) and isinstance(host, str) and isinstance(allowed, bool)):
        return None
    if type(port) is not int or type(moved) is not int or not (reason is None or isinstance(reason, str)):
        return None
    return EgressRecord(time, host, port, allowed, moved, reason)
