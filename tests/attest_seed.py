"""For the approval-record tests: a pushed run's rows as the workflow leaves them, and small git repositories."""

import hashlib
import os
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ddra.attest import facts, statement
from ddra.attest.facts import Facts, PatchFile
from ddra.core.patch_hash import patch_sha256
from ddra.core.states import State
from ddra.publish import ledger
from ddra.publish.ledger import Status
from ddra.storage import evidence, runs
from ddra.storage.db import Conn
from ddra.storage.evidence import Evidence

REPO = "acme/widget"
HEAD, COMMIT = "a" * 40, "b" * 40
IMAGE = "node:24@sha256:" + "0" * 64
FILES = {"src/greet.js": b"fmt.format(name);\n"}
APPROVAL = {"approved_by": "maintainer", "approved_by_id": 41, "approval": "comment 1234", "rereads_kept": True}
NOW = datetime(2026, 12, 23, 10, 0, 0, tzinfo=UTC)
TO_APPROVAL = (State.PREFLIGHT, State.REPAIRING, State.VERIFYING, State.AWAITING_APPROVAL)


def contents(files: Mapping[str, bytes]) -> dict[tuple[str, str], dict[str, Any]]:
    """Every evidence row's content, in the shape the verification steps write."""

    def check(exit_code: int) -> dict[str, Any]:
        return {"exit_code": exit_code, "timed_out": False, "install_failed": False, "duration_s": 1.25,
                "outcomes": {"a secret test name": "passed"}, "output_tail_sha256": "c" * 64,
                "image": IMAGE}  # fmt: skip

    named = {p: {"bytes": len(c), "sha256": hashlib.sha256(c).hexdigest()} for p, c in files.items()}
    return {
        ("check_output", "base"): check(0),
        ("check_output", "head"): check(1),
        ("check_output", "patched"): check(0),
        ("edge_inputs", "release_notes"): {"state": "NOT RUN", "reason": "some text", "cases": []},
        ("gate_findings", "gates"): {"findings": ["untouched_importer"], "where": [{"path": "p", "lines": ["x"]}]},
        ("patch", "patch"): {"patch_sha256": patch_sha256(files), "files": named},
    }


def seed_push(
    conn: Conn,
    number: int = 7,
    *,
    repo: str = REPO,
    head: str = HEAD,
    commit: str = COMMIT,
    files: Mapping[str, bytes] = FILES,
    approval: Mapping[str, Any] = APPROVAL,
    status: Status = Status.CONFIRMED,
    without: tuple[tuple[str, str], ...] = (),
) -> str:
    """A run up to its push. `without`: evidence rows that were not written."""
    run = runs.create(conn, repo=repo, pr_number=number, head_sha=head, base_sha="base")
    assert run is not None
    for key, content in contents(files).items():
        if key not in without:
            evidence.record(conn, run.run_id, *key, content)
    for state in TO_APPROVAL:
        runs.transition(conn, run.run_id, state)
    runs.transition(conn, run.run_id, State.PUBLISHING, data={**approval, "patch_sha256": patch_sha256(files)})
    op_key = f"{run.run_id}:commit:1"
    ledger.record_intent(conn, op_key=op_key, run_id=run.run_id, repo=repo, branch="bump", parent_sha=head)
    ledger.set_status(conn, op_key, status, result_sha=commit if status is Status.CONFIRMED else None)
    conn.commit()
    return run.run_id


def make_facts(files: Mapping[str, bytes] = FILES, *, head: str = HEAD, commit: str = COMMIT) -> Facts:
    """The same without a database."""
    rows = tuple(Evidence(k, label, evidence.digest(c), c) for (k, label), c in sorted(contents(files).items()))
    named = tuple(PatchFile(p, len(c), hashlib.sha256(c).hexdigest()) for p, c in sorted(files.items()))
    return Facts(
        run_id=runs.run_id_for(REPO, 7, head),
        repo=REPO,
        pr_number=7,
        approved_head=head,
        commit=commit,
        patch_sha256=patch_sha256(files),
        files=named,
        approver="maintainer",
        approver_id=41,
        comment_id=1234,
        approval_recorded_at=NOW,
        evidence=rows,
        check_image=IMAGE,
    )


def payload(found: facts.Facts | None = None) -> bytes:
    return statement.build(
        found or make_facts(),
        ddra_version="0.8.0",
        workflow_version="ddra-11",
        signed_at=datetime(2026, 12, 23, 10, 1, tzinfo=UTC),
    )


@dataclass
class Git:
    """A repository made with plumbing, so a test can write any tree."""

    dir: Path

    def run(self, *args: str, stdin: bytes = b"") -> str:
        env = {
            "PATH": os.environ["PATH"], "HOME": str(self.dir), "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@example.invalid",
        }  # fmt: skip
        done = subprocess.run(["git", *args], cwd=self.dir, env=env, input=stdin, capture_output=True, check=True)
        return done.stdout.decode().strip()

    def init(self, *args: str) -> Git:
        self.dir.mkdir(parents=True, exist_ok=True)
        self.run("init", "-q", "-b", "main", *args)
        return self

    def blob(self, data: bytes) -> str:
        return self.run("hash-object", "-w", "--stdin", "--no-filters", stdin=data)

    def tree(self, files: Mapping[str, tuple[str, bytes]]) -> str:
        """{path: (mode, content)}; folders are made. A 160000 entry's content is the commit id."""
        here: list[bytes] = []
        folders: dict[str, dict[str, tuple[str, bytes]]] = {}
        for path, (mode, data) in files.items():
            top, slash, rest = path.partition("/")
            if slash:
                folders.setdefault(top, {})[rest] = (mode, data)
                continue
            kind, oid = ("commit", data.decode()) if mode == "160000" else ("blob", self.blob(data))
            here.append(f"{mode} {kind} {oid}\t{top}".encode())
        here += [f"040000 tree {self.tree(inside)}\t{name}".encode() for name, inside in folders.items()]
        return self.run("mktree", "-z", stdin=b"".join(line + b"\0" for line in here))

    def commit(self, files: Mapping[str, tuple[str, bytes]], *parents: str) -> str:
        args = [part for p in parents for part in ("-p", p)]
        oid = self.run("commit-tree", self.tree(files), *args, "-m", "m")
        self.run("update-ref", "refs/heads/main", oid)
        return oid
