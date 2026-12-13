"""Test-only crash injection: SIGKILL this process when the named point is armed."""

import os
import signal

from spike.common import jsonl
from spike.dbos_kill.settings import KILL_ENV, LEDGER


def armed(name: str) -> bool:
    return os.environ.get(KILL_ENV) == name


def failpoint(name: str) -> None:
    if armed(name):
        jsonl.append(LEDGER, "killed", at=name)
        os.kill(os.getpid(), signal.SIGKILL)
