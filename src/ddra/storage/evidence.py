"""evidence: what verification saw, kept with the run. One row per (run, kind, label); small, never file contents.

  check_output / base | head | patched   exit code, timeout, install failure, duration, the output tail's sha256
                                         and the container image the check ran in
  patch        / patch                   the patch sha256 and each file's path, size and sha256
  gate_findings / gates                  the integrity, risk and partial-migration finding codes
  edge_inputs  / release_notes           the release-notes gate's state, reason and per-case verdicts (each call
                                         from the notes as its sha256, never its text)

Written from the verification steps' bodies. A step body that runs again after a crash rewrites its row (the latest
execution is the one DBOS records and the verdict uses), and the run's audit gets an `evidence` event naming the row
and its sha256 whenever a row is new or changed, so the audit trail shows what the decision rested on.
"""

import hashlib
import json
from dataclasses import dataclass
from typing import Any

from ddra.storage.db import Conn

AUDIT_KIND = "evidence"


@dataclass(frozen=True)
class Evidence:
    kind: str
    label: str
    sha256: str
    content: dict[str, Any]


def digest(content: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(content, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def record(conn: Conn, run_id: str, kind: str, label: str, content: dict[str, Any]) -> bool:
    """Insert or replace the (run, kind, label) row. Returns True when it was new or changed (and audited)."""
    sha = digest(content)
    with conn.transaction():
        row = conn.execute(
            "INSERT INTO evidence (run_id, kind, label, sha256, content) VALUES (%s, %s, %s, %s, %s)"
            " ON CONFLICT (run_id, kind, label) DO UPDATE SET sha256 = EXCLUDED.sha256, content = EXCLUDED.content,"
            " created_at = now() WHERE evidence.sha256 <> EXCLUDED.sha256 RETURNING id",
            (run_id, kind, label, sha, json.dumps(content, sort_keys=True)),
        ).fetchone()
        if row is not None:
            conn.execute(
                "INSERT INTO audit_events (run_id, kind, data) VALUES (%s, %s, %s)",
                (run_id, AUDIT_KIND, json.dumps({"kind": kind, "label": label, "sha256": sha, "evidence_id": row[0]})),
            )
    return row is not None


def for_run(conn: Conn, run_id: str) -> list[Evidence]:
    rows = conn.execute(
        "SELECT kind, label, sha256, content FROM evidence WHERE run_id = %s ORDER BY kind, label", (run_id,)
    ).fetchall()
    out: list[Evidence] = []
    for kind, label, sha, content in rows:
        data = content if isinstance(content, dict) else json.loads(str(content))
        out.append(Evidence(str(kind), str(label), str(sha), data))
    return out
