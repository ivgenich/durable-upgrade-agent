"""What the service recorded about one pushed repair, read from Postgres, or the reason it is not enough.

Nothing is worked out or filled in here. A run gets a record only when its rows say all of it and agree:
- the PUBLISHING transition's audit row: who approved (login and GitHub user id), the comment, the patch sha256;
- the audit row of each approval read again before a retry of the push: the same person and comment;
- the action_ledger COMMIT row, CONFIRMED: the head the commit was written on, and our commit;
- the evidence rows verification wrote, each still equal to its own sha256.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from ddra.storage import evidence
from ddra.storage.db import Conn
from ddra.storage.evidence import Evidence
from ddra.storage.runs import APPROVAL_REREAD

APPROVE_FIRST = "approve_first"
# What verification writes for every run that reaches an approval (workflows/verify_steps.py, edge_steps.py).
NEEDED = (
    ("check_output", "base"),
    ("check_output", "head"),
    ("check_output", "patched"),
    ("edge_inputs", "release_notes"),
    ("gate_findings", "gates"),
    ("patch", "patch"),
)
_COMMENT = re.compile(r"comment ([1-9][0-9]*)")


class GapError(Exception):
    """The run has no record, and why. The text is ours, so it may be stored and printed."""


@dataclass(frozen=True)
class PatchFile:
    path: str
    size: int
    sha256: str


@dataclass(frozen=True)
class Facts:
    run_id: str
    repo: str
    pr_number: int
    approved_head: str
    commit: str
    patch_sha256: str
    files: tuple[PatchFile, ...]
    approver: str
    approver_id: int
    comment_id: int
    approval_recorded_at: datetime  # when the approval was read again and recorded, before the first try
    evidence: tuple[Evidence, ...]
    check_image: str | None  # None: the run's evidence was written before the image was kept


def read(conn: Conn, run_id: str) -> Facts:
    with conn.transaction():
        run = conn.execute("SELECT repo, pr_number FROM repair_runs WHERE run_id = %s", (run_id,)).fetchone()
        pushes = conn.execute(
            "SELECT repo, parent_sha, result_sha FROM action_ledger"
            " WHERE run_id = %s AND kind = 'COMMIT' AND status = 'CONFIRMED' AND result_sha IS NOT NULL",
            (run_id,),
        ).fetchall()
        publishing = conn.execute(
            "SELECT data, created_at FROM audit_events"
            " WHERE run_id = %s AND kind = 'transition' AND data->>'to' = 'PUBLISHING' ORDER BY id",
            (run_id,),
        ).fetchall()
        rereads = conn.execute(
            "SELECT data FROM audit_events WHERE run_id = %s AND kind = %s", (run_id, APPROVAL_REREAD)
        ).fetchall()
        rows = evidence.for_run(conn, run_id)
    if run is None:
        raise GapError("there is no such run")
    if len(pushes) != 1:
        raise GapError("it has no confirmed push" if not pushes else "it has more than one confirmed push")
    if len(publishing) != 1:
        raise GapError("its audit rows are gone (pruned or purged)" if not publishing else "it has two approvals")
    repo, parent, commit = (str(v) if v is not None else "" for v in pushes[0])
    if repo.lower() != str(run[0]).lower() or not parent:
        raise GapError("the ledger row of its push does not match the run")
    data, at = publishing[0]
    assert isinstance(data, dict)
    assert isinstance(at, datetime)
    login, user_id, comment_id = _approval(data)
    if any(not isinstance(r[0], dict) or _named(r[0]) != _named(data) for r in rereads):
        # Which of the tries landed is not known for certain, so neither is whose approval the commit rests on.
        raise GapError("a retry of the push had another approval than the first try, so who approved it is not certain")
    sha = data.get("patch_sha256")
    content = _evidence(rows)
    patch = content[("patch", "patch")]
    if not isinstance(sha, str) or patch.get("patch_sha256") != sha:
        raise GapError("the approved patch hash and the patch evidence do not agree")
    image = content[("check_output", "patched")].get("image")
    return Facts(
        run_id=run_id,
        repo=str(run[0]),
        pr_number=int(str(run[1])),
        approved_head=parent,
        commit=commit,
        patch_sha256=sha,
        files=_files(patch),
        approver=login,
        approver_id=user_id,
        comment_id=comment_id,
        approval_recorded_at=at.astimezone(UTC),
        evidence=tuple(rows),
        check_image=image if isinstance(image, str) else None,
    )


def _approval(data: Mapping[str, Any]) -> tuple[str, int, int]:
    policy = data.get("policy")  # written only on the auto route, where nobody approves
    if policy is not None:
        raise GapError("no person approved it: it was pushed under the auto policy")
    login, user_id = data.get("approved_by"), data.get("approved_by_id")
    comment = _COMMENT.fullmatch(str(data.get("approval")))
    if not isinstance(login, str) or not login or not isinstance(user_id, int) or comment is None:
        raise GapError("who approved it was not recorded in full (runs before v0.7.0)")
    if data.get("rereads_kept") is not True:
        raise GapError("whether a retry of the push had another approval was not recorded (approved before v0.8.0)")
    return login, user_id, int(comment.group(1))


def _named(data: Mapping[str, Any]) -> tuple[Any, Any]:
    """The person by id, not by login, which can change; and the comment."""
    return data.get("approved_by_id"), data.get("approval")


def _evidence(rows: list[Evidence]) -> dict[tuple[str, str], dict[str, Any]]:
    content = {(row.kind, row.label): row.content for row in rows}
    if missing := [f"{kind}/{label}" for kind, label in NEEDED if (kind, label) not in content]:
        raise GapError(f"evidence was not written: {', '.join(missing)}")
    if changed := [f"{row.kind}/{row.label}" for row in rows if evidence.digest(row.content) != row.sha256]:
        raise GapError(f"evidence does not match its own sha256: {', '.join(changed)}")
    return content


def _files(patch: Mapping[str, Any]) -> tuple[PatchFile, ...]:
    files = patch.get("files")
    if not isinstance(files, dict) or not files:
        raise GapError("the patch evidence names no file")
    try:
        return tuple(PatchFile(str(p), int(f["bytes"]), str(f["sha256"])) for p, f in sorted(files.items()))
    except KeyError, TypeError, ValueError:
        raise GapError("the patch evidence has another shape") from None
