"""Crash injection for the kill matrix. DDRA_FAILPOINT=<name> makes the process SIGKILL itself at that point.

Production never sets the variable; the check is one dict lookup.
"""

import os
import signal
import time

ENV = "DDRA_FAILPOINT"


def failpoint(name: str) -> None:
    if os.environ.get(ENV) == name:
        os.kill(os.getpid(), signal.SIGKILL)
        while True:  # macOS lets this thread run on for a moment after the kill: do no more work
            time.sleep(1)
