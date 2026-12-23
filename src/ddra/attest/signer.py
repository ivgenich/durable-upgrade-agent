"""Make the records: one pass over the pushed runs that have none, or one run on demand.

Outside the workflows: a pass reads finished rows and adds an audit event, so no recorded step changes. One process at
a time: a Postgres advisory lock, which the command `ddra-admin attest sign` takes too. A pass that dies leaves either
the whole record or none, and the next pass does the rest. Errors stay here: a run that cannot be signed is said once.
"""

import logging
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime

import psycopg

from ddra.attest import dsse, facts, records, statement
from ddra.attest.facts import GapError
from ddra.attest.keys import SigningKey
from ddra.attest.statement import StatementError
from ddra.core import version
from ddra.storage.db import Conn
from ddra.storage.lock_conn import connect_for_lock
from ddra.workflows.dbos_setup import APPLICATION_VERSION

log = logging.getLogger(__name__)
LOCK = "ddra:attest"
LOCK_APPLICATION = "ddra-attest"  # the session's name in pg_stat_activity
MAX_RUNS_PER_PASS = 20
COMMAND_WAIT_S = 30.0


class BusyError(RuntimeError):
    """Another process held the lock for the whole wait."""


def sign_run(conn: Conn, key: SigningKey, run_id: str) -> None:
    """Raises GapError when the run lacks what a record needs."""
    found = facts.read(conn, run_id)
    try:
        payload = statement.build(
            found,
            ddra_version=version.installed(),
            workflow_version=APPLICATION_VERSION,
            signed_at=datetime.now(UTC),
        )
    except StatementError as exc:
        raise GapError(f"its rows do not fit a record: {exc}") from None
    except KeyError, TypeError, ValueError:
        raise GapError("an evidence row has another shape") from None
    records.keep(conn, run_id, key.key_id, dsse.sign(payload, key))


@contextmanager
def locked(database_url: str, wait_s: float = 0.0) -> Iterator[Conn | None]:
    """An autocommit connection that holds the lock, or None when another process has it. Closing it frees the lock."""
    with connect_for_lock(database_url, LOCK_APPLICATION) as conn:
        deadline = time.monotonic() + wait_s
        while True:
            row = conn.execute("SELECT pg_try_advisory_lock(hashtext(%s))", (LOCK,)).fetchone()
            if row and row[0]:
                yield conn
                return
            if time.monotonic() >= deadline:
                yield None
                return
            time.sleep(0.2)


@dataclass
class Signer:
    database_url: str
    key: SigningKey
    stopping: threading.Event = field(default_factory=threading.Event)
    _failed: set[str] = field(default_factory=set)  # unexpected errors, not tried again until a restart

    def run_once(self) -> int:
        """How many records were made."""
        with locked(self.database_url) as conn:
            if conn is None:
                return 0  # another process is on it
            made = 0
            todo = [run_id for run_id in records.due(conn) if run_id not in self._failed]
            for run_id in todo[:MAX_RUNS_PER_PASS]:
                if self.stopping.is_set():
                    break
                made += self._sign(conn, run_id)
            return made

    def _sign(self, conn: Conn, run_id: str) -> bool:
        try:
            sign_run(conn, self.key, run_id)
        except GapError as exc:
            records.skip(conn, run_id, str(exc))
            log.warning("run %s: no approval record: %s", run_id, exc)
            return False
        except psycopg.Error:
            raise  # the database: the pass fails, and the loop tries again
        except Exception as exc:  # a row of a shape we did not expect: its text may quote the row, so only its type
            self._failed.add(run_id)
            log.error("run %s: no approval record (%s); tried again after a restart", run_id, type(exc).__name__)
            return False
        log.info("run %s: approval record signed", run_id)
        return True


@dataclass(frozen=True)
class Outcome:
    run_id: str
    made: bool
    why: str = ""  # why not, when not made
    gap: bool = False  # the run lacks what a record needs


def sign_now(database_url: str, key: SigningKey, run_ids: list[str], wait_s: float = COMMAND_WAIT_S) -> list[Outcome]:
    """For the command: also a run older than the window, one skipped before, or one signed with another key."""
    out = []
    with locked(database_url, wait_s) as conn:
        if conn is None:
            raise BusyError("another process is signing records; try again")
        for run_id in run_ids:
            if records.signed_with(conn, run_id, key.key_id):
                out.append(Outcome(run_id, False, "it has a record signed with this key already"))
                continue
            try:
                sign_run(conn, key, run_id)
                out.append(Outcome(run_id, True))
            except GapError as exc:
                out.append(Outcome(run_id, False, str(exc), gap=True))
    return out
