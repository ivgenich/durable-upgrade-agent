"""Inbox upkeep, from the drainer's periodic pass: dead-letter rows that used up their attempts, delete old rows.

A row that reached MAX_ATTEMPTS (inbox_processor) and whose last lease has run out is marked dead: dead_at and
processed_at set, so it is never claimed again, and an `inbox_dead` audit event keeps its delivery id, event,
attempts and last error after the row itself is deleted. Processed rows (dead ones included) older than the
retention period are deleted: the inbox is an intake buffer, the audit trail is the record.
"""

import json
from dataclasses import dataclass

from ddra.publish.ledger import Conn
from ddra.storage.inbox_processor import LEASE_S, MAX_ATTEMPTS

DEAD_AUDIT = "inbox_dead"
RETENTION_DAYS = 14.0


@dataclass(frozen=True)
class Swept:
    dead: list[str]
    deleted: int


def sweep(
    conn: Conn,
    *,
    retention_days: float = RETENTION_DAYS,
    max_attempts: int = MAX_ATTEMPTS,
    lease_s: float = LEASE_S,
) -> Swept:
    with conn.transaction():
        rows = conn.execute(
            "UPDATE webhook_inbox SET dead_at = now(), processed_at = now(), claimed_at = NULL"
            " WHERE processed_at IS NULL AND attempts >= %s"
            " AND (claimed_at IS NULL OR claimed_at < now() - make_interval(secs => %s))"
            " RETURNING delivery_id, event, attempts, last_error",
            (max_attempts, lease_s),
        ).fetchall()
        for delivery_id, event, attempts, last_error in rows:
            data = {"delivery_id": delivery_id, "event": event, "attempts": attempts, "last_error": last_error}
            conn.execute(
                "INSERT INTO audit_events (run_id, kind, data) VALUES (NULL, %s, %s)", (DEAD_AUDIT, json.dumps(data))
            )
        deleted = conn.execute(
            "DELETE FROM webhook_inbox WHERE processed_at < now() - make_interval(secs => %s)",
            (retention_days * 86400.0,),
        ).rowcount
    return Swept([str(r[0]) for r in rows], max(deleted, 0))
