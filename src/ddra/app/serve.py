"""`ddra-serve [--host H] [--port P] [--log-file PATH] [--crash-record PATH] [--launchd-log PATH]`: run the service
(webhooks, or polling with DDRA_INGEST=poll).

Settings come from DDRA_* (and ANTHROPIC_API_KEY) in the environment, then `.env`, then ~/.config/ddra/ddra.env.
`--log-file` writes every log line to a file that rotates at 10 MB (5 kept), as the launchd agent does.
`--crash-record` turns on the crash-loop guard (app/crash_guard.py) and `--launchd-log` rotates launchd's stderr
file at start; the launchd agent passes both.

The command is `cli`: it runs `main` and then leaves the process at once (`_leave`). After a stop signal uvicorn
closes the port, the app's shutdown closes DBOS, and uvicorn sends itself the signal again, which ends an ordinary
process. A process that is PID 1 in its container (the image, the compose stack) is not ended by that signal, so
`main` returned there, and Python then waited for DBOS's worker threads: about a minute, or as long as a run's
wait for an approval lasts, while the container still counted as healthy, until Docker killed it. Those threads
can do nothing useful by then (DBOS is closed), and the runs they held are recovered at the next start either way.
"""

import argparse
import contextlib
import logging
import os
import sys
import time
import traceback
from collections.abc import Callable
from pathlib import Path
from typing import Any, NoReturn

import uvicorn

from ddra.app import crash_guard, instance_lock
from ddra.app.logs import console_config, rotating_config
from ddra.console.errors import explain, plain_errors
from ddra.core import hard_exit, secret_files, version

log = logging.getLogger(__name__)


@plain_errors("ddra-serve")
def main(argv: list[str] | None = None, *, run: Callable[..., Any] = uvicorn.run) -> int:
    p = argparse.ArgumentParser(prog="ddra-serve", description=__doc__)
    version.add_flag(p)
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8000)
    p.add_argument("--log-file", type=Path, default=None)
    p.add_argument("--crash-record", type=Path, default=None)
    p.add_argument("--launchd-log", type=Path, default=None)
    args = p.parse_args(argv)
    secret_files.load()  # <NAME>_FILE secrets (the compose stack), before the app reads its settings
    if args.launchd_log is not None:
        crash_guard.rotate(args.launchd_log.expanduser())
    log_config = console_config() if args.log_file is None else rotating_config(args.log_file.expanduser())
    extra: dict[str, Any] = {"log_config": log_config}
    if args.crash_record is None:
        run("ddra.app.main:create_app", factory=True, host=args.host, port=args.port, **extra)
        return 0
    record = args.crash_record.expanduser()
    hard_exit.configure(lambda: _hard_exit_code(record))
    started = time.time()
    instance_lock.clear_refused()
    failed = False
    try:
        run("ddra.app.main:create_app", factory=True, host=args.host, port=args.port, **extra)
    except SystemExit as exc:  # uvicorn exits 3 when the app factory or its start-up fails
        failed = exc.code not in (0, None)
    except Exception as exc:
        if (line := explain(exc)) is None:
            log.exception("ddra-serve stopped with an error")
        else:
            _say(f"ddra-serve: {line}")
        failed = True
    code = crash_guard.after_exit(record, started, failed, refused=instance_lock.refused())
    if failed and code == crash_guard.GAVE_UP:
        _say(crash_guard.gave_up_message(record))
    return code


def cli() -> NoReturn:
    """The `ddra-serve` command (pyproject.toml): `main`, then out without waiting for worker threads."""
    run_and_leave(main)


def run_and_leave(command: Callable[[], int]) -> NoReturn:
    try:
        code: object = command()
    except SystemExit as exc:  # argparse (--help, a bad flag), a start-up error explained in one line
        code = exc.code
    except KeyboardInterrupt:
        code = 130
    except BaseException:  # as Python itself would: the traceback, exit code 1; worker threads may be alive here too
        traceback.print_exc()
        code = 1
    _leave(code)


# The tests replace it (tests/conftest.py): the real one would end the test process, silently and with exit code 0.
_exit: Callable[[int], NoReturn] = os._exit


def _leave(code: object) -> NoReturn:
    """Exit now with the code `sys.exit(code)` would give. `os._exit` skips Python's own shutdown, so the log
    handlers and the two streams are flushed here, before it."""
    if isinstance(code, str):  # what sys.exit does with a message
        print(code, file=sys.stderr)
    number = 0 if code is None else code if isinstance(code, int) else 1
    logging.shutdown()
    for stream in (sys.stdout, sys.stderr):
        with contextlib.suppress(OSError, ValueError):  # a closed pipe must not keep the process
            stream.flush()
    _exit(number)


def _say(message: str) -> None:
    """To the log, which may be a file, and to stderr."""
    log.error(message)
    print(message, file=sys.stderr)


def _hard_exit_code(record: Path) -> int:
    """For core/hard_exit: stamp the crash record; past the limit, exit 0 so launchd stops restarting the service."""
    code = crash_guard.after_hard_exit(record)
    if code == crash_guard.GAVE_UP:
        _say(crash_guard.gave_up_message(record, hard=True))
    return code
