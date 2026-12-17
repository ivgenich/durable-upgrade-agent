"""The file `ddra-admin prune --export-audit` appends deleted audit and evidence rows to, before they go.

One JSON object per line: {"table": "<table>", "row": {...}}. The file is opened for append only, created with
mode 0600 and never through a symlink. Each batch is written and fsynced before its delete commits, so a crash
in between can leave a row in the file that is still in the database; the next prune writes it again. Nothing is
deleted without being in the file.
"""

import os
from pathlib import Path

ALLOWED_TABLES = frozenset({"audit_events", "evidence"})


class AuditExport:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)

    def __call__(self, table: str, rows: list[str]) -> None:
        if table not in ALLOWED_TABLES:
            raise ValueError(f"not an audit table: {table!r}")
        data = "".join(f'{{"table":"{table}","row":{row}}}\n' for row in rows).encode()
        view = memoryview(data)
        while view:
            view = view[os.write(self._fd, view) :]
        os.fsync(self._fd)

    def close(self) -> None:
        os.close(self._fd)
