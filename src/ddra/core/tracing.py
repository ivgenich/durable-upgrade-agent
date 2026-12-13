"""One JSONL span file per run (always on, no backend needed). Each line: name, start, duration, status, attrs.

Attribute values are truncated and never include secrets: callers pass ids, counts and hashes, not content.
Exporting the same spans to Langfuse/OTLP is configuration on top of this file, not a code path the run needs.
"""

import json
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

MAX_ATTR_CHARS = 500


def _clean(attrs: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in attrs.items():
        if isinstance(value, (int, float, bool)) or value is None:
            out[key] = value
        else:
            out[key] = str(value)[:MAX_ATTR_CHARS]
    return out


class Tracer:
    def __init__(self, directory: Path, run_id: str) -> None:
        safe = "".join(c if c.isalnum() or c in "-_." else "_" for c in run_id)
        directory.mkdir(parents=True, exist_ok=True)
        self.path = directory / f"{safe}.spans.jsonl"

    def _write(self, record: dict[str, Any]) -> None:
        with self.path.open("a") as f:
            f.write(json.dumps(record, sort_keys=True) + "\n")

    @contextmanager
    def span(self, name: str, **attrs: Any) -> Iterator[dict[str, Any]]:
        """Yields a dict the caller can add result attributes to before the span closes."""
        extra: dict[str, Any] = {}
        start = time.time()
        status = "ok"
        try:
            yield extra
        except BaseException as exc:
            status = f"error:{type(exc).__name__}"
            raise
        finally:
            self._write(
                {
                    "name": name,
                    "start": round(start, 3),
                    "duration_s": round(time.time() - start, 3),
                    "status": status,
                    "attrs": _clean({**attrs, **extra}),
                }
            )
