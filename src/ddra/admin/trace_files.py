"""The trace files of runs that prune and purge-repo delete: one `<run>.spans.jsonl` per run (core/tracing.py).

They stand in `traces` under the run folders: `<work dir>/runs/traces` for ddra-serve, `<work dir>/live/traces` for
ddra-live, which records its runs in the same database. Notices and repair rounds trace into their run's file
(workflows/step_trace.py), so a run has one name in each folder.

Only a regular file directly in such a folder, with exactly the name of a run given here, is deleted. Links are never
followed: a `traces` that is a link is left alone, and so is a link inside it. Every call goes through the folder's
descriptor, so swapping the folder for a link meanwhile does not send a delete elsewhere. The name keeps letters,
digits, `-`, `_` and `.` of the run id and turns the rest into `_`.
"""

import os
import stat
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path

from ddra.core.config import Settings
from ddra.core.tracing import span_file


def folders(cfg: Settings) -> tuple[Path, ...]:
    """Where the service and ddra-live write traces under these settings."""
    return (cfg.runs_dir / "traces", cfg.work_dir.expanduser() / "live" / "traces")


class TraceFiles:
    """The trace folders, opened once. `remove` counts in a dry run and deletes with `apply`."""

    def __init__(self, paths: Iterable[Path]) -> None:
        self._open: dict[Path, tuple[int, set[str]]] = {}
        self.not_read: list[str] = []  # folders this process could not look into, with the reason
        self.found = 0
        self.skipped = 0  # a link or a folder with a trace file's name
        self.failed = 0
        for path in paths:
            try:
                fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            except FileNotFoundError:
                self.not_read.append(f"{path} (not there)")
                continue
            except OSError as exc:
                why = "a link, never followed" if path.is_symlink() else exc.strerror or type(exc).__name__
                self.not_read.append(f"{path} ({why})")
                continue
            self._open[path] = (fd, set(os.listdir(fd)))  # noqa: PTH208 - a descriptor, not a path

    def close(self) -> None:
        for fd, _ in self._open.values():
            os.close(fd)
        self._open = {}

    def remove(self, run_ids: Iterable[str], *, apply: bool) -> None:
        for run_id in run_ids:
            for path, (fd, names) in self._open.items():
                name = span_file(path, run_id).name
                if name in names:
                    self._one(fd, name, apply)

    def _one(self, fd: int, name: str, apply: bool) -> None:
        try:
            if not stat.S_ISREG(os.stat(name, dir_fd=fd, follow_symlinks=False).st_mode):
                self.skipped += 1
                return
            if apply:
                os.unlink(name, dir_fd=fd)  # a link put there meanwhile would go itself, never its target
            self.found += 1
        except FileNotFoundError:
            return
        except OSError:
            self.failed += 1

    def lines(self, verb: str) -> list[str]:
        where = ", ".join(str(p) for p in self._open)
        out = [f"{verb}: trace files {self.found}" + (f", in {where}" if where else "")]
        if self.not_read:
            out.append("no trace files read in: " + ", ".join(self.not_read))
        if self.skipped:
            out.append(f"left alone, a link or a folder with the name of a trace file: {self.skipped}")
        if self.failed:
            out.append(f"trace files that could not be deleted: {self.failed}. Run this as the service's own user.")
        return out


@contextmanager
def opened(paths: Iterable[Path]) -> Iterator[TraceFiles]:
    files = TraceFiles(paths)
    try:
        yield files
    finally:
        files.close()
