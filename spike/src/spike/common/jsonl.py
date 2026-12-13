"""Append-only JSON-lines evidence log, fsynced per line so a SIGKILL cannot lose a written event."""

import json
import os
import time
from pathlib import Path
from typing import Any


def append(path: Path, event: str, **fields: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps({"t": round(time.time(), 2), "pid": os.getpid(), "event": event, **fields})
    with path.open("a") as f:
        f.write(line + "\n")
        f.flush()
        os.fsync(f.fileno())


def read(path: Path, offset: int = 0) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    with path.open() as f:
        f.seek(offset)
        return [json.loads(line) for line in f if line.strip()]
