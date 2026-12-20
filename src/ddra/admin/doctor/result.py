"""One doctor line per check, and how the lines are printed (text or JSON) and turned into an exit code."""

import json
from dataclasses import asdict, dataclass
from typing import Literal

Status = Literal["OK", "WARN", "FAIL"]

HOST_NOTE = (
    "host checks (settings file loading at start, database, sandbox engine, TLS) are not doctor's:"
    " see the start-up refusals, GET /healthz and ddra-alert"
)


@dataclass(frozen=True)
class Line:
    check: str  # a check id: the reason table (doctor/reasons.py) maps each refusal reason to one
    status: Status
    why: str
    fix: str = ""  # what to do; empty for OK


def ok(check: str, why: str) -> Line:
    return Line(check, "OK", why)


def warn(check: str, why: str, fix: str) -> Line:
    return Line(check, "WARN", why, fix)


def fail(check: str, why: str, fix: str) -> Line:
    return Line(check, "FAIL", why, fix)


def exit_code(lines: list[Line]) -> int:
    """0: the repo would get runs (no FAIL); 1: it would not."""
    return 1 if any(line.status == "FAIL" for line in lines) else 0


def text(repo: str, lines: list[Line]) -> str:
    width = max((len(line.check) for line in lines), default=0)
    out = [f"ddra-admin doctor {repo}"]
    for line in lines:
        out.append(f"{line.status:<4}  {line.check:<{width}}  {line.why}")
        if line.fix:
            out.append(f"{'':<4}  {'':<{width}}  -> {line.fix}")
    verdict = "would get runs" if exit_code(lines) == 0 else "gets no run until each FAIL is fixed"
    out.append(f"{repo}: {verdict}")
    out.append(f"note: {HOST_NOTE}")
    return "\n".join(out) + "\n"


def as_json(repo: str, lines: list[Line]) -> str:
    body = {
        "repo": repo,
        "runs": exit_code(lines) == 0,
        "checks": [asdict(line) for line in lines],
        "note": HOST_NOTE,
    }
    return json.dumps(body, indent=2) + "\n"
