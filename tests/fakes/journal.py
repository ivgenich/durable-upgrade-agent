"""Append-only record of every request and every write that took effect.

Tests count duplicates from here, never from the service's own ledger.
"""

import re
import time
from collections import Counter
from dataclasses import dataclass, field

OP_TRAILER = "Ddra-Op"
_TRAILER_RE = re.compile(rf"^{OP_TRAILER}: (\S+)\s*$", re.MULTILINE)


def parse_op_key(text: str) -> str | None:
    """The last `Ddra-Op: <key>` line in a commit message or comment body."""
    found = _TRAILER_RE.findall(text)
    return found[-1] if found else None


@dataclass(frozen=True)
class RequestEntry:
    method: str
    path: str
    route: str
    outcome: str  # "applied", "fault:<kind>", "not_found", "error"
    at: float = field(default_factory=time.time)  # wall clock, for request rates (scripts/load)


@dataclass(frozen=True)
class WriteEntry:
    kind: str  # "commit" | "comment" | "ref" | "external_push"
    repo: str
    op_key: str | None
    oid: str  # commit sha, ref sha, or str(comment id)


class Journal:
    def __init__(self) -> None:
        self.requests: list[RequestEntry] = []
        self.writes: list[WriteEntry] = []

    def record_request(self, method: str, path: str, route: str, outcome: str) -> None:
        self.requests.append(RequestEntry(method, path, route, outcome))

    def record_write(self, kind: str, repo: str, op_key: str | None, oid: str) -> None:
        self.writes.append(WriteEntry(kind, repo, op_key, oid))

    def writes_of(self, kind: str, op_key: str | None = None) -> list[WriteEntry]:
        return [w for w in self.writes if w.kind == kind and (op_key is None or w.op_key == op_key)]

    def duplicates(self, kind: str = "commit") -> dict[str, int]:
        """op_key -> count, for every op key written more than once. Empty means no op key was written twice."""
        counts = Counter(w.op_key for w in self.writes if w.kind == kind and w.op_key is not None)
        return {key: n for key, n in counts.items() if n > 1}

    def requests_to(self, route: str) -> list[RequestEntry]:
        return [r for r in self.requests if r.route == route]
