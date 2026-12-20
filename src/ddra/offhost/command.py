"""The command hook: DDRA_BACKUP_COPY_COMMAND, a copy tool that takes `SOURCE DESTINATION`, as cp, scp, rsync,
`rclone copyto` and `aws s3 cp` do. It is split like a shell line (config.py) and run without a shell. The copy runs
`<command> <local file> <DDRA_BACKUP_COPY_TO>/<name>`; the read-back runs `<command> <DDRA_BACKUP_COPY_TO>/<name>
<local file>`. Each run is stopped after TRANSFER_S (30 minutes).

The tool gets a reduced environment: not the service's own settings and secrets (DDRA_*, the database URL, the API
key). It keeps KEEP below (paths, locale, the ssh agent, proxies and CA files, in both cases for the proxies) and
every variable starting with KEEP_PREFIXES, so the tool finds its own config file, ssh keys or credentials.

Its output goes nowhere: a tool may print a URL or a key. A failure says the exit code; run the same command by hand
to see why.
"""

import os
import subprocess
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from ddra.offhost.transport import TRANSFER_S, CopyError, check_size

KEEP = (
    "PATH",
    "HOME",
    "USER",
    "LOGNAME",
    "LANG",
    "LC_ALL",
    "TMPDIR",
    "XDG_CONFIG_HOME",
    "SSH_AUTH_SOCK",
    "HTTPS_PROXY",
    "https_proxy",
    "HTTP_PROXY",
    "http_proxy",
    "NO_PROXY",
    "no_proxy",
    "SSL_CERT_FILE",
    "CLOUDSDK_CONFIG",
)
KEEP_PREFIXES = ("AWS_", "RCLONE_", "B2_", "AZURE_", "GOOGLE_APPLICATION_CREDENTIALS")

Run = Callable[[list[str]], int]  # argv -> exit code (-1: did not start or timed out)


def tool_env(environ: Mapping[str, str]) -> dict[str, str]:
    return {k: v for k, v in environ.items() if k in KEEP or k.startswith(KEEP_PREFIXES)}


def run_tool(argv: list[str]) -> int:
    try:
        done = subprocess.run(  # noqa: S603 - argv from the operator's own setting, never through a shell
            argv,
            env=tool_env(os.environ),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=TRANSFER_S,
            check=False,
        )
    except OSError, subprocess.TimeoutExpired:
        return -1
    return done.returncode


@dataclass(frozen=True)
class CommandTransport:
    argv: tuple[str, ...]  # the command, already split (config.py)
    dest: str
    run: Run = field(default=run_tool, compare=False)

    def remote(self, name: str) -> str:
        return f"{self.dest.rstrip('/')}/{name}"

    def put(self, local: Path, name: str) -> None:
        self._call([*self.argv, str(local), self.remote(name)], "copy")

    def get(self, name: str, local: Path, *, max_bytes: int, what: str = "download") -> None:
        self._call([*self.argv, self.remote(name), str(local)], what)
        check_size(local, max_bytes)

    def describe(self) -> str:
        return f"command {Path(self.argv[0]).name}"

    def _call(self, argv: list[str], what: str) -> None:
        rc = self.run(argv)
        if rc != 0:
            how = "did not start or timed out" if rc == -1 else f"exit {rc}"
            raise CopyError(f"{what} command {Path(argv[0]).name} failed ({how}); run it by hand to see why")
