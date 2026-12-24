"""The name ddra's processes register under with DBOS, and the repair of databases that hold another one.

DBOS gives each workflow version, and each workflow, to one application name, and refuses to launch a process of
another name under a version that has an owner. Until v0.8.0 `ddra-live` launched as `ddra-live` and `ddra-serve` as
`ddra`, with one version: whichever ran first on a database locked the other out. Now both use APP_NAME (the executor
slots stay apart: dbos_setup.py). A database that an older `ddra-live` ran on first still names that owner, so each
process moves those rows to APP_NAME before it launches, one process at a time.
"""

import logging

import psycopg
from dbos import DBOSClient

from ddra.workflows import dbos_setup

APP_NAME = "ddra"
OLD_LIVE_NAME = "ddra-live"
_OWNED = (
    "SELECT EXISTS (SELECT 1 FROM dbos.application_versions WHERE application_name = %(name)s)"
    " OR EXISTS (SELECT 1 FROM dbos.workflow_status WHERE application_name = %(name)s"
    " AND status IN ('PENDING', 'ENQUEUED', 'DELAYED', 'SUSPENDED'))"
)
_HAS_OWNERS = (
    "SELECT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema = 'dbos'"
    " AND table_name = 'application_versions' AND column_name = 'application_name')"
)

log = logging.getLogger(__name__)


class OldLiveRunningError(RuntimeError):
    """A `ddra-live` of an older release still runs on this database, so its rows cannot be moved."""


def take_over(database_url: str) -> bool:
    """Move what an older `ddra-live` owns to APP_NAME; True when there was something to move. Safe to repeat."""
    with psycopg.connect(database_url, autocommit=True) as conn:
        if not _true(conn.execute(_HAS_OWNERS).fetchone()):  # a new database, or one of an older DBOS
            return False
        conn.execute("SELECT pg_advisory_lock(hashtext('ddra:app-owner'))")  # freed when the connection closes
        if not _true(conn.execute(_OWNED, {"name": OLD_LIVE_NAME}).fetchone()):
            return False
        _move(database_url)
    return True


def _move(database_url: str) -> None:
    slots = [f"{OLD_LIVE_NAME}-{n}" for n in range(dbos_setup.MAX_SLOTS)]
    if len(dbos_setup.dead_executors(database_url, OLD_LIVE_NAME, slots)) < len(slots):
        raise OldLiveRunningError(
            "a ddra-live of an older release still runs on this database. Stop it, then start again: its run goes on"
        )
    client = DBOSClient(system_database_url=database_url)
    try:
        client.rename_application(OLD_LIVE_NAME, APP_NAME)
    finally:
        client.destroy()
    log.warning("moved the workflows an older ddra-live owned in this database to %s", APP_NAME)


def _true(row: tuple[object, ...] | None) -> bool:
    return bool(row and row[0])
