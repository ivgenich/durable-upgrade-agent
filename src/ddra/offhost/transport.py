"""What a destination must do: put a local file under a name, and get it back. Errors carry fixed texts only."""

from pathlib import Path
from typing import Protocol


class CopyError(RuntimeError):
    """A copy, read-back or fetch failed. The message names no credential and no command output."""


class Transport(Protocol):
    def put(self, local: Path, name: str) -> None: ...

    def get(self, name: str, local: Path) -> None: ...

    def describe(self) -> str:
        """For logs: the kind of destination, never a credential."""
        ...
