"""The statement a record signs: an in-toto Statement v1 with our own predicate, built from facts and read back.

The fields are described for a reader in docs/attestation/repair-approval-v1.md. Reading is strict: that page says a
verifier refuses a field it does not know, so a change of the fields needs a new version of the type.
No file content, test name, model text or secret is in it. File paths are.
"""

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from ddra.attest.facts import APPROVE_FIRST, Facts, PatchFile
from ddra.attest.strict_json import shown
from ddra.core import patch_hash
from ddra.storage import evidence
from ddra.storage.evidence import Evidence

STATEMENT_TYPE = "https://in-toto.io/Statement/v1"
# Never changed once a release signed with it.
PREDICATE_TYPE = "https://github.com/ivgenich/durable-upgrade-agent/blob/main/docs/attestation/repair-approval-v1.md"
MAX_FILES = 10_000
_SHA256 = re.compile(r"[0-9a-f]{64}")
_COMMIT = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
_REPO = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
_TIME = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ")


class StatementError(ValueError):
    """The statement is not one this version makes. The message is safe to print."""


@dataclass(frozen=True)
class Statement:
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
    approval_recorded_at: str
    evidence: tuple[tuple[str, str, str], ...]  # kind, label, sha256
    signed_at: str


def _time(at: datetime) -> str:
    return at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _plain_facts(row: Evidence) -> dict[str, Any]:
    """The verdict in a few plain values. Codes, numbers and states only: never a path, a test name or other text."""
    c = row.content
    match row.kind:
        case "check_output":
            return {
                "exitCode": int(c["exit_code"]),
                "timedOut": bool(c["timed_out"]),
                "installFailed": bool(c["install_failed"]),
            }
        case "gate_findings":
            return {"findings": [str(code) for code in c["findings"]]}
        case "edge_inputs":
            return {"state": str(c["state"])}
        case _:
            return {}


def build(facts: Facts, *, ddra_version: str, workflow_version: str, signed_at: datetime) -> bytes:
    """The bytes to sign."""
    predicate = {
        "repository": facts.repo,
        "pullRequest": facts.pr_number,
        "runId": facts.run_id,
        "approvedHead": {"gitCommit": facts.approved_head},
        "pushedCommit": {"gitCommit": facts.commit},
        "patch": {
            "algorithm": patch_hash.ALGORITHM,
            "sha256": facts.patch_sha256,
            "files": [{"path": f.path, "bytes": f.size, "sha256": f.sha256} for f in facts.files],
        },
        "approval": {
            "policy": APPROVE_FIRST,
            "approver": {"login": facts.approver, "githubUserId": facts.approver_id},
            "commentId": facts.comment_id,
            "recordedAt": _time(facts.approval_recorded_at),
        },
        "evidence": [
            {"kind": r.kind, "label": r.label, "sha256": r.sha256, "facts": _plain_facts(r)} for r in facts.evidence
        ],
        "checkImage": facts.check_image,
        "signer": {"ddraVersion": ddra_version, "workflowVersion": workflow_version},
        "signedAt": _time(signed_at),
    }
    statement = {
        "_type": STATEMENT_TYPE,
        "subject": [{"name": facts.repo, "digest": {"gitCommit": facts.commit}}],
        "predicateType": PREDICATE_TYPE,
        "predicate": predicate,
    }
    payload = json.dumps(statement, sort_keys=True, separators=(",", ":")).encode()
    read(json.loads(payload))  # never sign what our own verifier would refuse
    return payload


def _object(value: Any, where: str, **kinds: type | tuple[type, ...]) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise StatementError(f"{where} is not an object")
    if unknown := sorted({*value} - {*kinds}):
        raise StatementError(f"{where} has a field this version does not know: {shown(unknown[0])}")
    for name, kind in kinds.items():
        if name not in value:
            raise StatementError(f"{where} has no {name}")
        found = value[name]
        if not isinstance(found, kind) or (isinstance(found, bool) and kind is not bool):
            raise StatementError(f"{where}.{name} has the wrong type")
    return value


def _match(pattern: re.Pattern[str], value: str, where: str) -> str:
    if not pattern.fullmatch(value):
        raise StatementError(f"{where} has the wrong form: {shown(value)}")
    return value


def _commit(value: Any, where: str) -> str:
    return _match(_COMMIT, _object(value, where, gitCommit=str)["gitCommit"], where)


def _positive(value: int, where: str) -> int:
    if value <= 0:
        raise StatementError(f"{where} is not a positive number")
    return value


def read(value: Any) -> Statement:
    """A statement of ours, with every field checked, and the fields checked against each other."""
    top = _object(value, "the statement", _type=str, subject=list, predicateType=str, predicate=dict)
    if top["_type"] != STATEMENT_TYPE:
        raise StatementError(f"not an in-toto Statement v1: {shown(top['_type'])}")
    if top["predicateType"] != PREDICATE_TYPE:
        raise StatementError(f"not a repair approval record of version 1: {shown(top['predicateType'])}")
    p = _object(
        top["predicate"], "the predicate", repository=str, pullRequest=int, runId=str, approvedHead=dict,
        pushedCommit=dict, patch=dict, approval=dict, evidence=list, checkImage=(str, type(None)), signer=dict,
        signedAt=str,
    )  # fmt: skip
    _object(p["signer"], "signer", ddraVersion=str, workflowVersion=str)
    approval = _object(p["approval"], "approval", policy=str, approver=dict, commentId=int, recordedAt=str)
    approver = _object(approval["approver"], "approver", login=str, githubUserId=int)
    if approval["policy"] != APPROVE_FIRST or not approver["login"]:
        raise StatementError("the approval is not one a person gave")
    evidence_rows = tuple(_evidence_row(row) for row in p["evidence"])
    sha256, files = _patch(p["patch"])
    out = Statement(
        run_id=p["runId"],
        repo=_match(_REPO, p["repository"], "repository"),
        pr_number=_positive(p["pullRequest"], "pullRequest"),
        approved_head=_commit(p["approvedHead"], "approvedHead"),
        commit=_commit(p["pushedCommit"], "pushedCommit"),
        patch_sha256=sha256,
        files=files,
        approver=approver["login"],
        approver_id=_positive(approver["githubUserId"], "githubUserId"),
        comment_id=_positive(approval["commentId"], "commentId"),
        approval_recorded_at=_match(_TIME, approval["recordedAt"], "recordedAt"),
        evidence=evidence_rows,
        signed_at=_match(_TIME, p["signedAt"], "signedAt"),
    )
    _agree(out, top["subject"])
    return out


def _patch(value: Any) -> tuple[str, tuple[PatchFile, ...]]:
    patch = _object(value, "patch", algorithm=str, sha256=str, files=list)
    if patch["algorithm"] != patch_hash.ALGORITHM:
        raise StatementError(f"a patch hash this version cannot compute: {shown(patch['algorithm'])}")
    if not 0 < len(patch["files"]) <= MAX_FILES:
        raise StatementError("the patch names no file, or too many")
    files = []
    for item in patch["files"]:
        f = _object(item, "a patch file", path=str, bytes=int, sha256=str)
        if not f["path"] or f["bytes"] < 0:
            raise StatementError("a patch file has no path or a negative size")
        files.append(PatchFile(f["path"], f["bytes"], _match(_SHA256, f["sha256"], "a file's sha256")))
    if len({f.path for f in files}) != len(files):
        raise StatementError("the patch names a file twice")
    return _match(_SHA256, patch["sha256"], "the patch sha256"), tuple(files)


def _evidence_row(value: Any) -> tuple[str, str, str]:
    row = _object(value, "an evidence row", kind=str, label=str, sha256=str, facts=dict)
    return row["kind"], row["label"], _match(_SHA256, row["sha256"], "an evidence sha256")


def _agree(s: Statement, subject: list[Any]) -> None:
    """The parts that say the same thing twice must say the same."""
    if len(subject) != 1:
        raise StatementError("expected one subject")
    named = _object(subject[0], "the subject", name=str, digest=dict)
    if _commit(named["digest"], "the subject's digest") != s.commit or named["name"] != s.repo:
        raise StatementError("the subject is not the pushed commit")
    if s.commit == s.approved_head:
        raise StatementError("the pushed commit is the approved head itself")
    if not re.fullmatch(re.escape(f"ddra:v1:{s.repo}:{s.pr_number}:{s.approved_head}") + r"(:g[1-9]\d*)?", s.run_id):
        raise StatementError("the run id is not of this repository, pull request and head")
    # The evidence row of the patch holds the hashes and sizes only, so its own sha256 can be worked out again.
    content = {
        "patch_sha256": s.patch_sha256,
        "files": {f.path: {"bytes": f.size, "sha256": f.sha256} for f in s.files},
    }
    if [sha for kind, label, sha in s.evidence if (kind, label) == ("patch", "patch")] != [evidence.digest(content)]:
        raise StatementError("the patch and its evidence row do not agree")
