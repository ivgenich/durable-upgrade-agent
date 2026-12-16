"""Edge inputs taken from the release notes of the bumped range. Deterministic: no model writes them.

A candidate is a call written in code (an inline `code span` or a fenced block) on a line of the bumped range:
`name(args)` or `alias.name(args)`, where every argument is a plain literal (`literals`). The called name must be one
the patch uses (an identifier on a line it adds), so only behaviour the patch relies on is probed. An optional result
after the call, `// => value`, `// -> value` or `// returns value`, is the notes' documented result.
Not candidates: calls longer than `MAX_CALL_CHARS`, names starting with `__`, `constructor`, `prototype`, calls whose
arguments are not literals. At most `MAX_CANDIDATES`, in the order they appear; duplicates (same call) are dropped.
"""

import re
from dataclasses import dataclass

from ddra.release_notes import literals
from ddra.release_notes.limits import MAX_CALL_CHARS, MAX_CANDIDATES
from ddra.release_notes.sections import Line

_SPAN = re.compile(r"`([^`\n]{1,400})`")
_FENCE = re.compile(r"^\s{0,3}(```|~~~)")
_CALL = re.compile(
    r"^(?:(?:const|let|var)\s+[\w$]+\s*=\s*)?(?:await\s+)?"
    r"(?P<callee>[A-Za-z_$][\w$]{0,63}(?:\.[A-Za-z_$][\w$]{0,63})?)\((?P<args>.*?)\)\s*;?\s*"
    r"(?://\s*(?:=>|->|returns?:?)\s*(?P<expected>.+?))?\s*$"
)
_UNSAFE = re.compile(r"^(?:__.*|constructor|prototype)$")


@dataclass(frozen=True)
class Candidate:
    id: int
    version: str
    line: int
    breaking: bool
    call: str  # the call as written in the cleaned notes
    callee: str
    args: list[literals.JsonValue]
    documented: str | None  # canonical JSON of the documented result, if the notes give one


def _code_pieces(lines: list[Line]) -> list[tuple[Line, str]]:
    out: list[tuple[Line, str]] = []
    fenced = False
    for line in lines:
        if _FENCE.match(line.text):
            fenced = not fenced
            continue
        out.extend((line, piece) for piece in ([line.text.strip()] if fenced else _SPAN.findall(line.text)))
    return out


def _parse(piece: str) -> tuple[str, list[literals.JsonValue], str | None] | None:
    if len(piece) > MAX_CALL_CHARS or (m := _CALL.match(piece)) is None:
        return None
    callee = m["callee"]
    if any(_UNSAFE.match(part) for part in callee.split(".")):
        return None
    try:
        args = literals.parse(f"[{m['args']}]")
        documented = literals.dumps(literals.parse(m["expected"])) if m["expected"] else None
    except literals.NotLiteralError:
        return None
    return (callee, args, documented) if isinstance(args, list) else None


def extract(lines: list[Line], used: set[str]) -> list[Candidate]:
    found: list[Candidate] = []
    seen: set[str] = set()
    for line, piece in _code_pieces(lines):
        parsed = _parse(piece)
        if parsed is None or parsed[0].split(".")[-1] not in used:
            continue
        callee, args, documented = parsed
        key = literals.dumps([callee, args])
        if key in seen:
            continue
        seen.add(key)
        found.append(Candidate(len(found), line.version, line.number, line.breaking, piece, callee, args, documented))
        if len(found) >= MAX_CANDIDATES:
            break
    return found
