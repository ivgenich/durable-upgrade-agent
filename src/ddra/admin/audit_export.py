"""The file `ddra-admin prune --export-audit` appends audit and evidence rows and DBOS workflows to, before they go.

One JSON object per line, lines split on "\\n" only: {"table": "<table>", "row": {...}}. For audit_events and
evidence the row text is Postgres's to_jsonb output, which can hold characters such as U+2028 unescaped, so a reader
must not split on other line breaks. For dbos_workflows the row is built by admin/dbos_export.py.

The file must be a regular file that only its owner can read or write (mode 0600 or tighter); anything else is
refused, and a new file is created with mode 0600. The last path component is never followed if it is a symlink.
(The check reads the mode bits: on macOS an ACL could still grant others access without showing there.) An exclusive
flock keeps a second prune off the same file while this one has it open. Each batch is written and fsynced before
its delete commits; the file's directory is fsynced too, for a new file. A write that fails part-way is cut back to
where it started, so the next batch never lands on a broken line. A crash between the fsync and the commit can leave
rows in the file that are still in the database; the next prune writes them again. (table, row.id) identifies an
audit_events or evidence row; (table, row.workflow_id) a dbos_workflows row. DBOS's delete is not in our transaction:
its workflows are written before DBOS deletes them, and a crash between the two leaves them in both places.
"""

import contextlib
import fcntl
import os
import stat
from pathlib import Path

ALLOWED_TABLES = frozenset({"audit_events", "evidence", "dbos_workflows"})


class ExportFileError(Exception):
    """The export file is refused before anything is deleted."""


class ExportWriteError(ExportFileError):
    """A batch could not be written; nothing of it is deleted. Batches before it are deleted and in the file."""


class AuditExport:
    def __init__(self, path: Path) -> None:
        self.path = path
        try:
            flags = os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_NOCTTY
            self._fd = os.open(path, flags, 0o600)
        except OSError as exc:
            raise ExportFileError(_why(path, exc)) from exc
        try:
            self._check()
            self._lock()
            _fsync_dir(path.parent)  # the file may be new: make its name durable too
            self._end_line()
        except OSError as exc:
            os.close(self._fd)
            raise ExportFileError(f"cannot prepare {path}: {exc.strerror or exc}") from exc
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
            self._cut_back(start)  # the delete rolls back; leave no half line behind
            raise ExportWriteError(f"cannot write {self.path}: {exc.strerror or exc}") from exc
        except BaseException:
            self._cut_back(start)
            raise

    def close(self) -> None:
        os.close(self._fd)

    def _cut_back(self, start: int) -> None:
        """Best effort: the real error is what the caller sees. The flock keeps other prunes out, so `start` is
        still the end of what was committed."""
        with contextlib.suppress(OSError):
            os.ftruncate(self._fd, start)
            os.fsync(self._fd)

    def _lock(self) -> None:
        try:
            fcntl.flock(self._fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ExportFileError(f"{self.path} is in use by another prune") from exc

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
