"""Leave the process at once, but still through the crash guard.

Some failures must end the process without any cleanup: a lost executor slot (another process may now run our
workflows) or a database that stayed unreachable inside a step (the step must not be recorded as failed, so
recovery replays it). That is `os._exit`, which skips ddra-serve's own exit handling. So the exit code is asked
from a hook the service sets at start (`configure`): under launchd it stamps the crash-guard record and returns the
code that stops launchd once the exits come too often (app/crash_guard.py, after_hard_exit). With no hook, the
code is HARD_EXIT_CODE.
"""

import logging
import os
from collections.abc import Callable

HARD_EXIT_CODE = 70
log = logging.getLogger(__name__)

_exit_code: Callable[[], int] | None = None


def configure(exit_code: Callable[[], int] | None) -> None:
    global _exit_code
    _exit_code = exit_code


def code() -> int:
    """The exit code to use now. A hook that fails still lets the process exit."""
    if _exit_code is None:
        return HARD_EXIT_CODE
    try:
        return _exit_code()
    except Exception:
        log.exception("crash-guard hook failed; exiting %d", HARD_EXIT_CODE)
        return HARD_EXIT_CODE


def die(message: str) -> None:
    log.critical(message)
    os._exit(code())  # not sys.exit: no cleanup that could keep running workflows going
