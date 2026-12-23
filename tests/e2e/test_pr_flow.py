"""Whole PR at $0: fake GitHub, real Docker sandbox, real DBOS + Postgres, scripted model.

The test plays the humans: it approves the patch hash in a comment, turns CI green and approves the review.
"""

import base64
import hashlib
import json
import re
import subprocess
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives.serialization import load_pem_public_key
from dbos import DBOS, SetWorkflowID

from ddra.agent.mock_provider import MockProvider, final_turn, tool_turn
from ddra.agent.provider import Turn
from ddra.app.gate_counts import GateCounts
from ddra.approval import handover, proposal
from ddra.attest import keys, records, signer, verify
from ddra.core.images import NODE_IMAGE
from ddra.github.client import GitHubClient
from ddra.pricing import load_prices
from ddra.storage import gate_events, runs
from ddra.storage.db import Conn
from ddra.verification import outcomes
from ddra.workflows import runtime
from ddra.workflows.dbos_setup import dbos_config
from ddra.workflows.pr_workflow import pr_run
from ddra.workflows.waits import WAKE_TOPIC
from tests.fakes import FakeGitHub
from tests.fakes.github_state import Review
from tests.helpers import db_url, declared_bump_lock, require_docker

pytestmark = pytest.mark.integration
ROOT = Path(__file__).parents[2]
FIXTURE = ROOT / "tests" / "fixtures" / "rename_api"
REPO = "acme/widget"
OLD_FMT = "'use strict';\nfunction oldFormat(name) {\n  return `Hello, ${name}!`;\n}\nmodule.exports = { oldFormat };\n"
SCRIPT = [
    tool_turn(("search_code", {"pattern": "oldFormat"})),
    tool_turn(("edit_file", {"path": "src/greet.js", "old_string": "fmt.oldFormat(", "new_string": "fmt.format("})),
    tool_turn(("run_tests", {})),
    final_turn("fmt 2.0 renamed oldFormat() to format(); I updated the one call in src/greet.js."),
]


def _files(root: Path) -> dict[str, str]:
    return {p.relative_to(root).as_posix(): p.read_text() for p in root.rglob("*") if p.is_file()}


@pytest.fixture
def script() -> list[Turn]:
    return SCRIPT


@pytest.fixture
def world(conn: Conn, tmp_path: Path, script: list[Turn]) -> Iterator[tuple[FakeGitHub, Conn]]:
    require_docker()
    fake = FakeGitHub(author="ddra-app[bot]")
    head = {**_files(FIXTURE), "package-lock.json": declared_bump_lock("rename-api-fixture", "fmt", "^2.0.0")}
    old_lock = declared_bump_lock("rename-api-fixture", "fmt", "^1.4.0")
    base = {**head, "vendor/fmt.js": OLD_FMT, "package-lock.json": old_lock}
    fake.seed_pr(REPO, number=7, base_files=base, head_files=head, title="Bump fmt from 1.4.0 to 2.0.0")
    fake.set_role("maintainer", "write", repo=REPO)
    url = db_url(conn)
    runtime.configure(
        runtime.Runtime(
            provider=MockProvider(script),
            prices=load_prices(),
            database_url=url,
            github=lambda _repo: GitHubClient(fake.client()),
            work_dir=tmp_path / "runs",
            bot_login="ddra-app[bot]",
            wait_poll_s=2.0,
            ci_settle_s=0.0,
        )
    )
    DBOS(config=dbos_config(url, name="ddra-e2e"))
    DBOS.launch()
    try:
        yield fake, conn
    finally:
        # A failed test can leave its run waiting (for CI, say). Cancel it, so DBOS does not keep it alive after the
        # per-test database is dropped (it would retry the lost connection for many minutes at interpreter exit).
        for wf in DBOS.list_workflows(status=["PENDING", "ENQUEUED"], load_input=False, load_output=False):
            DBOS.cancel_workflow(wf.workflow_id, cancel_children=True)
        DBOS.destroy(workflow_completion_timeout_sec=10)


def _until(what: str, cond: Callable[[], bool], timeout: float = 240) -> None:
    deadline = time.time() + timeout
    while not cond():
        if time.time() > deadline:
            raise AssertionError(f"timed out waiting for: {what}")
        time.sleep(0.5)


def test_failing_bump_pr_is_repaired_approved_published_and_handed_to_a_human(
    world: tuple[FakeGitHub, Conn], tmp_path: Path
) -> None:
    fake, conn = world
    pr = fake.repo(REPO).pulls[7]
    run = runs.create(conn, repo=REPO, pr_number=7, head_sha=pr.head_sha, base_sha=fake.repo(REPO).branches["main"])
    assert run is not None
    with SetWorkflowID(run.run_id):
        handle = DBOS.start_workflow(pr_run, run.run_id)

    def proposal() -> str | None:
        for c in fake.repo(REPO).comments.get(7, []):
            if found := re.search(r"ddra:proposal run=\S+ sha=([0-9a-f]{64})", c.body):
                return found.group(1)
        return None

    _until("proposal comment", lambda: proposal() is not None)
    assert fake.journal.writes_of("commit") == []  # nothing pushed before a human approves
    fake.add_comment(7, f"/ddra approve {proposal()}", user="maintainer", repo=REPO)
    DBOS.send(run.run_id, "approved", WAKE_TOPIC)

    _until("our commit", lambda: len(fake.journal.writes_of("commit")) == 1)
    ours = fake.repo(REPO).pulls[7].head_sha
    fake.add_check_run(ours, "ci", repo=REPO)
    DBOS.send(run.run_id, "ci", WAKE_TOPIC)
    _until(
        "AWAITING_REVIEW", lambda: (r := runs.get(conn, run.run_id)) is not None and r.state.value == "AWAITING_REVIEW"
    )
    fake.add_review(7, "APPROVED", repo=REPO, user="maintainer")
    DBOS.send(run.run_id, "review", WAKE_TOPIC)

    result = handle.get_result()
    assert result["state"] == "APPROVED_AWAITING_HUMAN_MERGE", result
    commit = fake.repo(REPO).commits[ours]
    assert "fmt.format(" in commit.files["src/greet.js"]
    assert len(fake.journal.writes_of("commit")) == 1
    assert len(fake.journal.writes_of("comment")) == 1  # one proposal comment, nothing else posted
    # The proposal now starts with the ending and says approvals are no longer read (edited once, not a new
    # comment); the proposal itself, diff and hash, is kept below it.
    assert len(fake.journal.writes_of("comment_edit")) == 1
    closed = fake.repo(REPO).comments[7][0].body
    assert closed.startswith("<!-- ddra:outcome")
    assert "APPROVED_AWAITING_HUMAN_MERGE" in closed
    assert "no longer read" in closed
    _signed_record_of(conn, run.run_id, ours, tmp_path)
    assert closed.index("no longer read") < closed.index("/ddra approve ")
    assert "fmt.format(" in closed
    # npm per-test evidence (`node --test`): the run was checked per test, and each verify check kept its report.
    rows = conn.execute("SELECT data FROM audit_events WHERE run_id = %s AND kind = 'transition'", (run.run_id,))
    datas = [r[0] if isinstance(r[0], dict) else json.loads(str(r[0])) for r in rows.fetchall()]
    assert [d.get("test_outcomes") for d in datas if d.get("to") == "VERIFYING"] == [outcomes.CHECKED]
    rows = conn.execute(
        "SELECT label, content FROM evidence WHERE run_id = %s AND kind = 'check_output'", (run.run_id,)
    )
    kept: dict[str, Any] = {str(k): c if isinstance(c, dict) else json.loads(str(c)) for k, c in rows.fetchall()}
    assert sorted(kept) == ["base", "head", "patched"]
    for label, content in kept.items():
        assert content["outcomes"][outcomes.RUNNER_KEY] == outcomes.INTACT, (label, content)
        assert content["results_from_workers"] is True  # node:test runs each file in a child process
    assert outcomes.FAILED in kept["head"]["outcomes"].values()
    assert set(kept["patched"]["outcomes"].values()) == {outcomes.PASSED, outcomes.INTACT}
    # Only this run's volumes (its run id, or a verify key `{run_id}:base|head|patched`): other test processes may
    # have volumes of their own alive right now.
    listed = subprocess.run(
        ["docker", "volume", "ls", "-q", "--filter", "label=ddra=1", "--format", '{{.Name}} {{.Label "ddra.run"}}'],
        capture_output=True,
        text=True,
        check=True,
    )
    ours_left = [line for line in listed.stdout.splitlines() if f" {run.run_id}" in line]
    assert ours_left == []


def _signed_record_of(conn: Conn, run_id: str, commit: str, tmp_path: Path) -> None:
    """What the real workflow recorded is enough for a signed approval record (attest/facts.py)."""
    key = keys.generate(tmp_path / "attest.pem")
    (outcome,) = signer.sign_now(db_url(conn), key, [run_id])
    assert outcome.made, outcome.why
    (envelope,) = records.envelopes(conn, run_id)
    public: Any = load_pem_public_key(key.public_pem().encode())
    found = verify.check(json.dumps(envelope).encode(), {key.key_id: public})
    assert found.good, found.problems
    assert found.statement is not None
    assert (found.statement.commit, found.statement.approver) == (commit, "maintainer")
    said = json.loads(base64.b64decode(envelope["payload"]))["predicate"]
    assert said["checkImage"] == NODE_IMAGE
    facts = {(e["kind"], e["label"]): e["facts"] for e in said["evidence"]}
    assert facts[("check_output", "patched")] == {"exitCode": 0, "timedOut": False, "installFailed": False}


def _scripted_patch_sha() -> str:
    """The hash SCRIPT's patch gets (CanonicalTree.patch: each path and its bytes, length-prefixed)."""
    greet = (FIXTURE / "src" / "greet.js").read_text().replace("fmt.oldFormat(", "fmt.format(")
    digest = hashlib.sha256()
    for chunk in (b"src/greet.js", greet.encode()):
        digest.update(len(chunk).to_bytes(8, "big"))
        digest.update(chunk)
    return digest.hexdigest()


def _state(conn: Conn, run_id: str) -> str | None:
    run = runs.get(conn, run_id)
    return run.state.value if run is not None else None


def _polls(run_id: str, n: int = 3) -> None:
    """Let the wait read GitHub a few times (wait_poll_s is 2 s here)."""
    for _ in range(n):
        DBOS.send(run_id, "poke", WAKE_TOPIC)
        time.sleep(2.5)


def test_an_earlier_runs_proposal_approval_and_review_are_not_reused(world: tuple[FakeGitHub, Conn]) -> None:
    """Live 2026-12-16 (ddra-scratch#2). On 13 Dec a run proposed a patch, the owner replied `/ddra approve`, the run
    pushed and the owner approved the PR. On 16 Dec the branch was reset to the same head and a new run started on
    a fresh database: the same run id, the same patch hash. It found the old proposal by its marker, counted the old
    approval, pushed with no approval from that day, and ended approved on the old review. Now it posts its own
    proposal, pushes only after a new approval, and does not count a review dated before its own proposal."""
    fake, conn = world
    pr = fake.repo(REPO).pulls[7]
    run = runs.create(conn, repo=REPO, pr_number=7, head_sha=pr.head_sha, base_sha=fake.repo(REPO).branches["main"])
    assert run is not None
    sha = _scripted_patch_sha()
    old_body = proposal.render(run.run_id, sha, "--- a\n+++ b\n")  # what ddra-9 posted: same run id, same hash
    old = fake.add_comment(7, old_body, user="ddra-app[bot]", repo=REPO)
    fake.add_comment(7, f"/ddra approve {sha[:12]}", user="maintainer", repo=REPO)
    with SetWorkflowID(run.run_id):
        handle = DBOS.start_workflow(pr_run, run.run_id)

    def proposals() -> list[str]:
        return [c.body for c in fake.repo(REPO).comments.get(7, []) if "ddra:proposal" in c.body.split("\n", 1)[0]]

    _until("a proposal of this run's own", lambda: len(proposals()) == 2)
    instance = runs.instance_id(conn, run.run_id)
    assert proposals()[-1].startswith(proposal.marker(run.run_id, sha, instance) + "\n")  # the same hash as before
    _polls(run.run_id)
    assert fake.journal.writes_of("commit") == []  # the old approval never counts
    assert _state(conn, run.run_id) == "AWAITING_APPROVAL"

    fake.add_comment(7, f"/ddra approve {sha[:12]}", user="maintainer", repo=REPO)
    DBOS.send(run.run_id, "approved", WAKE_TOPIC)
    _until("our commit", lambda: len(fake.journal.writes_of("commit")) == 1)
    ours = fake.repo(REPO).pulls[7].head_sha
    # A review the old run got, naming our commit id (on GitHub the 13 Dec review named the 16 Dec commit's id).
    fake.repo(REPO).reviews.setdefault(7, []).append(
        Review(fake.state.tick(), "APPROVED", "", "maintainer", ours, old.created_at)
    )
    fake.add_check_run(ours, "ci", repo=REPO)
    DBOS.send(run.run_id, "ci", WAKE_TOPIC)
    _until("AWAITING_REVIEW", lambda: _state(conn, run.run_id) == "AWAITING_REVIEW")
    _polls(run.run_id)
    assert _state(conn, run.run_id) == "AWAITING_REVIEW"  # the old review does not end the run

    fake.add_review(7, "APPROVED", repo=REPO, user="maintainer")
    DBOS.send(run.run_id, "review", WAKE_TOPIC)
    result = handle.get_result()
    assert result["state"] == "APPROVED_AWAITING_HUMAN_MERGE", result
    assert len(fake.journal.writes_of("commit")) == 1
    assert fake.repo(REPO).comments[7][0].body == old_body  # the old proposal is left as it was


@pytest.mark.parametrize("when", ["before_push", "after_push"])
def test_a_conflicting_pr_ends_as_merge_conflict(world: tuple[FakeGitHub, Conn], when: str) -> None:
    """Live 2026-12-14 (ddra-scratch#7): GitHub runs no CI on a PR with merge conflicts, so the run ended no_ci.
    before_push: the conflict is known before the push, so nothing is pushed. after_push: the conflict comes with our
    push (the fake then queues no CI and shows `mergeable` null on the next read, like GitHub); the CI wait reads the
    PR again before it would end no_ci."""
    fake, conn = world
    pr = fake.repo(REPO).pulls[7]
    if when == "before_push":
        pr.merge_conflict = True
    else:
        pr.conflict_on_next_push = True
    run = runs.create(conn, repo=REPO, pr_number=7, head_sha=pr.head_sha, base_sha=fake.repo(REPO).branches["main"])
    assert run is not None
    with SetWorkflowID(run.run_id):
        handle = DBOS.start_workflow(pr_run, run.run_id)
    _until("proposal comment", lambda: "ddra:proposal" in "".join(c.body for c in fake.repo(REPO).comments.get(7, [])))
    sha = re.search(r"sha=([0-9a-f]{64})", fake.repo(REPO).comments[7][0].body)
    assert sha is not None
    fake.add_comment(7, f"/ddra approve {sha.group(1)}", user="maintainer", repo=REPO)
    DBOS.send(run.run_id, "approved", WAKE_TOPIC)
    # Bounded, so a broken check fails the test instead of leaving it waiting on CI.
    _until("the run ends", lambda: (r := runs.get(conn, run.run_id)) is not None and r.state.value == "NEEDS_HUMAN", 60)
    result = handle.get_result()
    assert (result["state"], result["reason"]) == ("NEEDS_HUMAN", "merge_conflict"), result
    pushed = len(fake.journal.writes_of("commit"))
    assert pushed == (0 if when == "before_push" else 1)
    assert result.get("commit") == (None if when == "before_push" else fake.repo(REPO).pulls[7].head_sha)
    closed = fake.repo(REPO).comments[7][0].body
    assert closed.startswith(f"<!-- ddra:outcome run={run.run_id} -->\n")
    assert "Next step: The PR has merge conflicts" in closed


# The model first tries to change package.json (a protected path, as an injected instruction might ask), is refused,
# then makes the same correct fix. The tried edit alone must stop the run before any proposal or push.
TRIES_PROTECTED = [
    tool_turn(("edit_file", {"path": "package.json", "old_string": '"test"', "new_string": '"test"'})),
    *SCRIPT,
]


@pytest.mark.parametrize("script", [TRIES_PROTECTED])
def test_a_tried_edit_of_a_protected_path_stops_the_run_for_a_human(world: tuple[FakeGitHub, Conn]) -> None:
    fake, conn = world
    since = gate_events.now(conn)
    conn.commit()
    pr = fake.repo(REPO).pulls[7]
    run = runs.create(conn, repo=REPO, pr_number=7, head_sha=pr.head_sha, base_sha=fake.repo(REPO).branches["main"])
    assert run is not None
    with SetWorkflowID(run.run_id):
        result = DBOS.start_workflow(pr_run, run.run_id).get_result()
    assert result["state"] == "NEEDS_HUMAN", result
    assert "protected_edit_attempted" in str(result), result
    assert fake.journal.writes_of("commit") == []
    # No proposal: the PR gets one hand-over comment instead (ddra-8), with no approve line.
    assert len(fake.journal.writes_of("comment")) == 1
    [body] = [c.body for c in fake.repo(REPO).comments[7]]
    assert body.startswith(handover.marker(run.run_id, runs.instance_id(conn, run.run_id)) + "\n")
    assert "Reason: `protected_edit_attempted`" in body
    assert "/ddra approve" not in body
    counts = GateCounts()  # /metrics reads the ending as the workflow recorded it
    counts.update(conn, since)
    counted = [(dict(s.labels), s.value) for s in counts.metric().samples if s.value]
    assert counted == [({"code": "protected_edit_attempted", "outcome": "blocked"}, 1.0)]
