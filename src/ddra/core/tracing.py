"""One JSONL span file per run (always on, no backend needed). One line per span:

    name, run_id, workflow_id, function_id, attempt, span_id, start, end, duration_s, outcome, attrs

Attribute values are truncated and never include secrets, file contents or prompts: callers pass ids, counts,
hashes, costs and token numbers. The writer is append-only, takes an exclusive lock per write (several processes may
append to one file), and is idempotent by span_id: a span already in the file is never written again.

Replay safety lives with the caller (ddra.workflows.step_trace): a DBOS step's span is written when its body has run,
and DBOS does not run the body of a step that already completed, so a replay writes nothing for it. A body that ran
but whose output DBOS never recorded (the process died in between) runs again after recovery: that is a real second
execution (a model call paid twice, say), so it gets its own span with attempt 2. The span_id of a step is
(workflow_id, function_id, the executing process), so one process never writes the same step twice.

Exporting the same spans to an OTLP backend is configuration on top of this file (ddra.core.trace_export), not a
code path the run needs.
"""

import fcntl
import json
import logging
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

MAX_ATTR_CHARS = 500
SUFFIX = ".spans.jsonl"
PROCESS_TOKEN = uuid.uuid4().hex[:16]  # names this process's executions in step span ids

log = logging.getLogger(__name__)


def _clean(attrs: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in attrs.items():
        if isinstance(value, (int, float, bool)) or value is None:
            out[key] = value
        else:
            out[key] = str(value)[:MAX_ATTR_CHARS]
    return out


def span_file(directory: Path, run_id: str) -> Path:
    safe = "".join(c if c.isalnum() or c in "-_." else "_" for c in run_id)
    return directory / f"{safe}{SUFFIX}"


def read_spans(path: Path) -> list[dict[str, Any]]:
    """Every complete line of a span file (a torn last line, from a kill mid-write, is skipped)."""
    return _parse(path.read_text()) if path.is_file() else []


def _parse(text: str) -> list[dict[str, Any]]:
    spans: list[dict[str, Any]] = []
    for line in text.splitlines():
        try:
            spans.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return spans


def _step_key(span: dict[str, Any]) -> tuple[object, ...]:
    return (span.get("workflow_id"), span.get("function_id"), span.get("name"))


class Tracer:
    def __init__(self, directory: Path, run_id: str) -> None:
        directory.mkdir(parents=True, exist_ok=True)
        self.run_id = run_id
        self.path = span_file(directory, run_id)

    def append(self, record: dict[str, Any]) -> bool:
        """Append one span unless its span_id is already in the file. Sets `attempt` (1 + the spans already written
        for the same workflow_id and function_id, or name). Returns True if it was written."""
        with self.path.open("a+") as f:
            fcntl.flock(f, fcntl.LOCK_EX)  # released when the file closes
            f.seek(0)
            text = f.read()
            seen = _parse(text)
            if any(s.get("span_id") == record["span_id"] for s in seen):
                return False
            same = _step_key(record)
            record["attempt"] = 1 + sum(_step_key(s) == same for s in seen)
            torn = bool(text) and not text.endswith("\n")  # a kill mid-write: start on a fresh line
            f.seek(0, 2)
            f.write(("\n" if torn else "") + json.dumps(record, sort_keys=True) + "\n")
            f.flush()
        return True

    @contextmanager
    def span(
        self, name: str, *, workflow_id: str | None = None, function_id: int | None = None, **attrs: Any
    ) -> Iterator[dict[str, Any]]:
        """Yields a dict the caller can add result attributes to before the span closes. A span with a function_id
        is a step's: its id is (workflow, function, this process). Writing never raises into the traced code."""
        extra: dict[str, Any] = {}
        start = time.time()
        outcome = "ok"
        try:
            yield extra
        except BaseException as exc:
            outcome = f"error:{type(exc).__name__}"
            raise
        finally:
            end = time.time()
            if function_id is not None:
                span_id = f"{workflow_id or self.run_id}#{function_id}#{PROCESS_TOKEN}"
            else:
                span_id = uuid.uuid4().hex
            record = {
                "name": name,
                "run_id": self.run_id,
                "workflow_id": workflow_id,
                "function_id": function_id,
                "span_id": span_id,
                "start": round(start, 3),
                "end": round(end, 3),
                "duration_s": round(end - start, 3),
                "outcome": outcome,
                "attrs": _clean({**attrs, **extra}),
            }
            try:
                self.append(record)
            except (OSError, ValueError) as exc:
                log.warning("span %s for %s not written: %s", name, self.run_id, exc)
