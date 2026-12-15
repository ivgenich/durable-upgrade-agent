"""A macOS notification through osascript. The text goes in as script arguments, never into the script source, so
no quote in a run id or reason can change what AppleScript runs."""

import subprocess
from collections.abc import Callable

TITLE = "ddra"
SCRIPT = ("on run argv", "display notification (item 1 of argv) with title (item 2 of argv)", "end run")

Run = Callable[[list[str]], int]


def run_osascript(argv: list[str]) -> int:
    return subprocess.run(argv, capture_output=True, timeout=30, check=False).returncode  # noqa: S603 - fixed argv


def argv_for(body: str, title: str = TITLE) -> list[str]:
    argv = ["osascript"]
    for line in SCRIPT:
        argv += ["-e", line]
    return [*argv, body[:240], title]


def notify(body: str, title: str = TITLE, run: Run = run_osascript) -> bool:
    return run(argv_for(body, title)) == 0
