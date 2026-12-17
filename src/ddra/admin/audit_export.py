"""The file `ddra-admin prune --export-audit` appends deleted audit and evidence rows to, before they go.

One JSON object per line, lines split on "\\n" only: {"table": "<table>", "row": {...}}. The row text is
Postgres's to_jsonb output, which can hold characters such as U+2028 unescaped, so a reader must not split on
other line breaks.

The file must be a regular file that only its owner can read or write (mode 0600 or tighter); anything else is
refused, and a new file is created with mode 0600. The last path component is never followed if it is a
symlink. Each batch is written and fsynced before its delete commits; a new file's directory is fsynced too. A
write that fails part-way is cut back to where it started, so the next batch never lands on a broken line. A
crash between the fsync and the commit can leave rows in the file that are still in the database; the next prune
writes them again. (table, row.id) identifies a row.
"""

import os
import stat
from pathlib import Path

ALLOWED_TABLES = frozenset({"audit_events", "evidence"})


class ExportFileError(Exception):
    """The export file is refused before anything is deleted."""


class AuditExport:
    def __init__(self, path: Path) -> None:
        self.path = path
        existed = path.exists() or path.is_symlink()
        try:
            flags = os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK
            self._fd = os.open(path, flags, 0o600)
        except OSError as exc:
            raise ExportFileError(_why(path, exc)) from exc
        try:
            self._check()
            if not existed:
                _fsync_dir(path.parent)
            self._end_line()
        except BaseException:
            os.close(self._fd)
            raise

    def __call__(self, table: str, rows: list[str]) -> None:
        if table not in ALLOWED_TABLES:
            raise ValueError(f"not an audit table: {table!r}")
        data = "".join(f'{{"table":"{table}","row":{row}}}\n' for row in rows).encode()
        start = os.fstat(self._fd).st_size
        try:
            view = memoryview(data)
            while view:
                view = view[os.write(self._fd, view) :]
            os.fsync(self._fd)
        except OSError as exc:
            os.ftruncate(self._fd, start)  # the delete rolls back; leave no half line behind
            raise ExportFileError(f"cannot write {self.path}: {exc.strerror or exc}") from exc
        except BaseException:
            os.ftruncate(self._fd, start)
            raise

    def close(self) -> None:
        os.close(self._fd)

    def _check(self) -> None:
        st = os.fstat(self._fd)
        if not stat.S_ISREG(st.st_mode):
            raise ExportFileError(f"{self.path} is not a regular file")
        if st.st_mode & 0o077:
            raise ExportFileError(
                f"{self.path} can be read or written by others (mode {stat.S_IMODE(st.st_mode):04o});"
                " it holds the audit trail: chmod 600 it, or name a new file"
            )
        if st.st_uid != os.geteuid():
            raise ExportFileError(f"{self.path} belongs to another user")
        os.set_blocking(self._fd, True)

    def _end_line(self) -> None:
        """A file that does not end in a newline (cut short by something else) gets one, so records stay whole."""
        size = os.fstat(self._fd).st_size
        if size and os.pread(self._fd, 1, size - 1) != b"\n":
            os.write(self._fd, b"\n")
            os.fsync(self._fd)


def _fsync_dir(directory: Path) -> None:
    fd = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _why(path: Path, exc: OSError) -> str:
    if path.is_symlink():
        return f"{path} is a symlink; name the file itself"
    if path.is_dir():
        return f"{path} is a directory; name a file in it"
    return f"cannot open {path}: {exc.strerror or exc}"
