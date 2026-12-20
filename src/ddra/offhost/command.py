"""The command hook: DDRA_BACKUP_COPY_COMMAND, a copy tool that takes `SOURCE DESTINATION`, as cp, scp, rsync,
`rclone copyto` and `aws s3 cp` do. It is split like a shell line and run without a shell. The copy runs
`<command> <local file> <DDRA_BACKUP_COPY_TO>/<name>`; the read-back runs `<command> <DDRA_BACKUP_COPY_TO>/<name>
<local file>`. The tool reads its own credentials (its config file, ssh keys, its environment variables).

Its output is not shown: a tool may print a URL or a key. A failure says the exit code; run the same command by hand
to see why.
"""

import os
import shlex
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from ddra.offhost.transport import CopyError

TIMEOUT_S = 3600.0

Run = Callable[[list[str]], int]  # argv -> exit code (-1: did not start or timed out)


def run_tool(argv: list[str]) -> int:
    try:
        done = subprocess.run(  # noqa: S603 - argv from the operator's own setting, never through a shell
            argv, env=dict(os.environ), capture_output=True, timeout=TIMEOUT_S, check=False
        )
    except OSError, subprocess.TimeoutExpired:
        return -1
    return done.returncode


@dataclass(frozen=True)
class CommandTransport:
    command: str
    dest: str
    run: Run = field(default=run_tool, compare=False)

    def _argv(self) -> list[str]:
        argv = shlex.split(self.command)
        if not argv:
            raise CopyError("DDRA_BACKUP_COPY_COMMAND is empty")
        return argv

    def remote(self, name: str) -> str:
        return f"{self.dest.rstrip('/')}/{name}"

    def put(self, local: Path, name: str) -> None:
        self._call([*self._argv(), str(local), self.remote(name)], "copy")

    def get(self, name: str, local: Path) -> None:
        self._call([*self._argv(), self.remote(name), str(local)], "read-back")

    def describe(self) -> str:
        return f"command {Path(self._argv()[0]).name}"

    def _call(self, argv: list[str], what: str) -> None:
        rc = self.run(argv)
        if rc != 0:
            how = "did not start or timed out" if rc == -1 else f"exit {rc}"
            raise CopyError(f"{what} command {Path(argv[0]).name} failed ({how}); run it by hand to see why")
