"""Small reads for /metrics that the 24-hour report (mac/report.py) does not already make."""

from datetime import datetime

from ddra.storage.db import Conn


def _int(row: tuple[object, ...] | None) -> int:
    return int(str(row[0])) if row and row[0] is not None else 0


def inbox_unprocessed(conn: Conn) -> int:
    """Deliveries stored and not processed yet (a dead one is marked processed, so it is not counted)."""
    return _int(conn.execute("SELECT count(*) FROM webhook_inbox WHERE processed_at IS NULL").fetchone())


def last_delivery_age_s(conn: Conn) -> float | None:
    """Seconds since the newest inbox row was stored (a webhook, or a poll pass's synthetic event); None: none."""
    row = conn.execute("SELECT EXTRACT(EPOCH FROM now() - max(received_at)) FROM webhook_inbox").fetchone()
    return None if row is None or row[0] is None else float(str(row[0]))


def runs_since(conn: Conn, since: datetime) -> tuple[int, int]:
    """(runs created, runs that reached an end state) at or after `since`, by the database's clock."""
    row = conn.execute(
        "SELECT count(*) FILTER (WHERE created_at >= %s), count(*) FILTER (WHERE terminal AND updated_at >= %s)"
        " FROM repair_runs WHERE created_at >= %s OR updated_at >= %s",
        (since, since, since, since),
    ).fetchone()
    if row is None:
        return 0, 0
    return int(str(row[0])), int(str(row[1]))


def runs_waiting(conn: Conn) -> int:
    """Runs waiting to start, whatever they wait for (storage/admission.py): made, workflow not started."""
    return _int(conn.execute("SELECT count(*) FROM repair_runs WHERE waiting AND NOT terminal").fetchone())
