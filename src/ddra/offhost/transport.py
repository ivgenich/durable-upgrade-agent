"""What a destination must do: put a local file under a name, and get it back. Errors carry fixed texts only.

Every transfer has a total deadline, TRANSFER_S (30 minutes), whatever the tool or server does. One copy is at
most three transfers (put, read-back; or fetch), so the systemd units allow 2 hours for a dump plus its copy.
"""

from pathlib import Path
from typing import Protocol

TRANSFER_S = 1800.0


class CopyError(RuntimeError):
    """A copy, read-back or fetch failed. The message names no credential and no command output."""


class Transport(Protocol):
    def put(self, local: Path, name: str) -> None: ...

    def get(self, name: str, local: Path, *, max_bytes: int, what: str = "download") -> None:
        """Download `name` into `local`. More than `max_bytes`: CopyError, and no `local` left behind. `what` names
        the transfer in errors: "download" (fetch) or "read-back" (after a copy)."""
        ...

    def describe(self) -> str:
        """For logs: the kind of destination, never a credential."""
        ...


def check_size(local: Path, max_bytes: int) -> None:
    """For a tool that wrote the file itself: refuse (and delete) a file over `max_bytes`."""
    if local.exists() and local.stat().st_size > max_bytes:
        local.unlink()
        raise CopyError(f"the download is larger than expected (over {max_bytes} bytes)")
