"""service_heartbeat: the running service says it is alive; `ddra-mac report` and its alerts read the age."""

import os
from dataclasses import dataclass
from datetime import datetime

from ddra.storage.db import Conn

NAME = "serve"


def beat(conn: Conn, *, version: str, ingest: str, started: bool = False, name: str = NAME) -> None:
    """Record a beat now. `started`: this process has just started (resets started_at)."""
    with conn.transaction():
        conn.execute(
            "INSERT INTO service_heartbeat (name, pid, version, ingest) VALUES (%s, %s, %s, %s)"
            " ON CONFLICT (name) DO UPDATE SET beat_at = now(), pid = EXCLUDED.pid, version = EXCLUDED.version,"
            " ingest = EXCLUDED.ingest, started_at = CASE WHEN %s THEN now() ELSE service_heartbeat.started_at END",
            (name, os.getpid(), version, ingest, started),
        )


@dataclass(frozen=True)
class Beat:
    beat_at: datetime
    age_s: float
    started_at: datetime
    pid: int
    version: str
    ingest: str


def last(conn: Conn, name: str = NAME) -> Beat | None:
    row = conn.execute(
        "SELECT beat_at, EXTRACT(EPOCH FROM now() - beat_at), started_at, pid, version, ingest"
        " FROM service_heartbeat WHERE name = %s",
        (name,),
    ).fetchone()
    if row is None:
        return None
    beat_at, age, started_at, pid, version, ingest = row
    assert isinstance(beat_at, datetime)
    assert isinstance(started_at, datetime)
    assert isinstance(pid, int)
    return Beat(beat_at, float(str(age)), started_at, pid, str(version), str(ingest))


def first_started(conn: Conn, name: str = NAME) -> datetime | None:
    """When this service first ran against this database (kept across restarts), or None if it never has."""
    row = conn.execute("SELECT first_started_at FROM service_heartbeat WHERE name = %s", (name,)).fetchone()
    return row[0] if row and isinstance(row[0], datetime) else None
