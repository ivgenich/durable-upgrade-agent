"""Webhook inbox: store first, decide later. A delivery id seen twice is stored once."""

import json
from typing import Any

from ddra.storage.db import Conn


def store(conn: Conn, *, delivery_id: str, event: str, payload: dict[str, Any]) -> bool:
    """Return True if this delivery is new. A NUL character (which Postgres cannot store in text or jsonb) is
    dropped from the stored payload; the other fields come from GitHub's own ids and names."""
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
                json.dumps(_without_nul(payload)),
            ),
        ).fetchone()
    return row is not None


def _without_nul(value: Any) -> Any:
    """The value with every NUL removed from its strings and keys (not from the JSON text: an escaped backslash
    before "u0000" must stay as it is)."""
    if isinstance(value, str):
        return value.replace("\x00", "")
    if isinstance(value, dict):
        return {_without_nul(k): _without_nul(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_without_nul(v) for v in value]
    return value
