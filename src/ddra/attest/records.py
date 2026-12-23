"""Where signed records are kept: an audit event of the run, `attestation`, with the whole envelope. No table is added.

prune and purge-repo treat it like the run's other audit rows: deleted with them, and written to --export-audit's file
when one is given. `attestation_skipped` says once why a run gets none.
"""

import json
from typing import Any

from ddra.storage.db import Conn

SIGNED = "attestation"
SKIPPED = "attestation_skipped"
# The service signs soon after the push. A push older than this, from before the key was set, is signed on demand only.
WINDOW_S = 7 * 24 * 3600.0

_DUE = """
SELECT l.run_id FROM action_ledger l
 WHERE l.kind = 'COMMIT' AND l.status = 'CONFIRMED' AND l.result_sha IS NOT NULL
   AND l.updated_at > now() - make_interval(secs => %(window)s)
   AND EXISTS (SELECT 1 FROM audit_events a
                WHERE a.run_id = l.run_id AND a.kind = 'transition' AND a.data->>'to' = 'PUBLISHING')
   AND NOT EXISTS (SELECT 1 FROM audit_events a WHERE a.run_id = l.run_id AND a.kind = ANY(%(done)s))
 ORDER BY l.updated_at, l.run_id
"""


def due(conn: Conn) -> list[str]:
    """Runs with a confirmed push and neither a record nor a reason for none. A purged run has no transition left."""
    rows = conn.execute(_DUE, {"window": WINDOW_S, "done": [SIGNED, SKIPPED]}).fetchall()
    return [str(r[0]) for r in rows]


def pushed_runs(conn: Conn, repo: str) -> list[str]:
    rows = conn.execute(
        "SELECT r.run_id FROM repair_runs r JOIN action_ledger l USING (run_id)"
        " WHERE lower(r.repo) = lower(%s) AND l.kind = 'COMMIT' AND l.status = 'CONFIRMED'"
        " ORDER BY l.updated_at, r.run_id",
        (repo,),
    ).fetchall()
    return [str(r[0]) for r in rows]


def envelopes(conn: Conn, run_id: str) -> list[dict[str, Any]]:
    """The run's records, oldest in front. More than one when it was signed again with another key."""
    rows = conn.execute(
        "SELECT data->'envelope' FROM audit_events WHERE run_id = %s AND kind = %s ORDER BY id", (run_id, SIGNED)
    ).fetchall()
    return [r[0] for r in rows if isinstance(r[0], dict)]


def signed_with(conn: Conn, run_id: str, key_id: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM audit_events WHERE run_id = %s AND kind = %s AND data->>'keyid' = %s LIMIT 1",
        (run_id, SIGNED, key_id),
    ).fetchone()
    return row is not None


def keep(conn: Conn, run_id: str, key_id: str, envelope: dict[str, Any]) -> None:
    _write(conn, run_id, SIGNED, {"keyid": key_id, "envelope": envelope})


def skip(conn: Conn, run_id: str, reason: str) -> None:
    _write(conn, run_id, SKIPPED, {"reason": reason})


def _write(conn: Conn, run_id: str, kind: str, data: dict[str, Any]) -> None:
    with conn.transaction():
        conn.execute(
            "INSERT INTO audit_events (run_id, kind, data) VALUES (%s, %s, %s)", (run_id, kind, json.dumps(data))
        )
