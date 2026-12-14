"""Whole PR at $0: fake GitHub, real Docker sandbox, real DBOS + Postgres, scripted model.

The test plays the humans: it approves the patch hash in a comment, turns CI green and approves the review.
"""

import re
import subprocess
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from dbos import DBOS, SetWorkflowID

from ddra.agent.mock_provider import MockProvider, final_turn, tool_turn
from ddra.agent.provider import Turn
from ddra.github.client import GitHubClient
from ddra.pricing import load_prices
from ddra.storage import runs
from ddra.storage.db import Conn
from ddra.workflows import runtime
from ddra.workflows.dbos_setup import dbos_config
from ddra.workflows.pr_workflow import pr_run
from ddra.workflows.waits import WAKE_TOPIC
from tests.fakes import FakeGitHub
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
        DBOS.destroy()


def _until(what: str, cond: Callable[[], bool], timeout: float = 240) -> None:
    deadline = time.time() + timeout
    while not cond():
        if time.time() > deadline:
            raise AssertionError(f"timed out waiting for: {what}")
        time.sleep(0.5)


def test_failing_bump_pr_is_repaired_approved_published_and_handed_to_a_human(world: tuple[FakeGitHub, Conn]) -> None:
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
    assert closed.index("no longer read") < closed.index("/ddra approve ")
    assert "fmt.format(" in closed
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


def test_a_conflicting_pr_is_handed_over_before_the_push(world: tuple[FakeGitHub, Conn]) -> None:
    """Live 2026-12-14 (ddra-scratch#7): GitHub runs no CI on a PR with merge conflicts, so a push could only end as
    no_ci. The run reads the conflict before the push and hands over with its own reason and next step."""
    fake, conn = world
    pr = fake.repo(REPO).pulls[7]
    pr.merge_conflict = True
    run = runs.create(conn, repo=REPO, pr_number=7, head_sha=pr.head_sha, base_sha=fake.repo(REPO).branches["main"])
    assert run is not None
    with SetWorkflowID(run.run_id):
        handle = DBOS.start_workflow(pr_run, run.run_id)
    _until("proposal comment", lambda: "ddra:proposal" in "".join(c.body for c in fake.repo(REPO).comments.get(7, [])))
    sha = re.search(r"sha=([0-9a-f]{64})", fake.repo(REPO).comments[7][0].body)
    assert sha is not None
    fake.add_comment(7, f"/ddra approve {sha.group(1)}", user="maintainer", repo=REPO)
    DBOS.send(run.run_id, "approved", WAKE_TOPIC)
    # Bounded: without the check the run pushes and then waits for CI that never comes.
    _until("the run ends", lambda: (r := runs.get(conn, run.run_id)) is not None and r.state.value == "NEEDS_HUMAN", 60)
    result = handle.get_result()
    assert (result["state"], result["reason"]) == ("NEEDS_HUMAN", "merge_conflict"), result
    assert fake.journal.writes_of("commit") == []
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
    pr = fake.repo(REPO).pulls[7]
    run = runs.create(conn, repo=REPO, pr_number=7, head_sha=pr.head_sha, base_sha=fake.repo(REPO).branches["main"])
    assert run is not None
    with SetWorkflowID(run.run_id):
        result = DBOS.start_workflow(pr_run, run.run_id).get_result()
    assert result["state"] == "NEEDS_HUMAN", result
    assert "protected_edit_attempted" in str(result), result
    assert fake.journal.writes_of("commit") == []
    assert fake.journal.writes_of("comment") == []
