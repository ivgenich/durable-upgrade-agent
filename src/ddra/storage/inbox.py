"""Webhook inbox: store first, decide later. A delivery id seen twice is stored once."""

import json
from typing import Any

from ddra.publish.ledger import Conn


def store(conn: Conn, *, delivery_id: str, event: str, payload: dict[str, Any]) -> bool:
    """Return True if this delivery is new."""
    pr = payload.get("pull_request") or {}
    with conn.transaction():
        row = conn.execute(
            "INSERT INTO webhook_inbox (delivery_id, event, action, repo, pr_number, head_sha, payload)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT (delivery_id) DO NOTHING RETURNING delivery_id",
            (
                delivery_id,
                event,
                payload.get("action"),
                payload.get("repository", {}).get("full_name", ""),
                pr.get("number"),
                pr.get("head", {}).get("sha"),
                json.dumps(payload),
            ),
        ).fetchone()
    return row is not None
