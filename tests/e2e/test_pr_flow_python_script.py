# ruff: noqa: E501 - the scripted turns keep one edit per line
"""A Python PR whose tests run through the repo's own script (the layout of ivgenich/ddra-scratch-python and of
the Garmin repo), through the whole service at $0: fake GitHub, real Docker sandbox with the PyPI-only proxy, real
DBOS + Postgres, scripted model. A script runner gets no per-test outcome check: the run records
`test_outcomes: not_available_script_runner` and the proposal says so in one plain sentence. Needs Docker and PyPI."""

import json
import re
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from dbos import DBOS, SetWorkflowID

from ddra.agent.mock_provider import MockProvider, final_turn, tool_turn
from ddra.github.client import GitHubClient
from ddra.pricing import load_prices
from ddra.storage import runs
from ddra.storage.db import Conn
from ddra.verification import outcomes
from ddra.workflows import runtime
from ddra.workflows.dbos_setup import dbos_config
from ddra.workflows.pr_workflow import pr_run
from ddra.workflows.waits import WAKE_TOPIC
from tests.fakes import FakeGitHub
from tests.helpers import db_url, require_docker

pytestmark = pytest.mark.integration
FIXTURE = Path(__file__).parents[2] / "tests" / "fixtures" / "script_runner_python"
REPO = "acme/coach"
OLD = "packaging==21.3 --hash=sha256:ef103e05f519cdc783ae24ea4e2e0f508a9c99b2d4969652eed6a2e1ea5bd522"
NEW = (
    "packaging==26.4 --hash=sha256:81383611a09c1bc0b08b76e0fd5829d7c6824c65b27a6aee339da133f4233ea2"
    " --hash=sha256:c4b671c41ddb9bf26e543c37723610d28fb6bf7affc4da17cf048d419d2c062a"
)
FIXED = """    releases = []
    for tag in tags:
        try:
            releases.append((parse(tag), tag))
        except InvalidVersion:
            continue
    return max(releases)[1] if releases else None"""
SCRIPT = [
    tool_turn(("edit_file", {"path": "ext/versions.py", "old_string": "import parse", "new_string": "import InvalidVersion, parse"})),
    tool_turn(("edit_file", {"path": "ext/versions.py", "old_string": "    return str(max(tags, key=parse))", "new_string": FIXED})),
    final_turn("packaging 22 removed LegacyVersion: parse('nightly') now raises InvalidVersion, so newest() skips such tags."),
]  # fmt: skip


@pytest.fixture
def world(conn: Conn, tmp_path: Path) -> Iterator[tuple[FakeGitHub, Conn]]:
    require_docker()
    fake = FakeGitHub(author="ddra-app[bot]")
    base = {p.relative_to(FIXTURE).as_posix(): p.read_text() for p in FIXTURE.rglob("*") if p.is_file()}
    head = {**base, "config/requirements-core.txt": base["config/requirements-core.txt"].replace(OLD, NEW)}
    assert head != base
    fake.seed_pr(REPO, number=1, base_files=base, head_files=head, title="Bump packaging from 21.3 to 26.4 in /config")
    fake.set_role("maintainer", "write", repo=REPO)
    url = db_url(conn)
    runtime.configure(
        runtime.Runtime(
            provider=MockProvider(SCRIPT),
            prices=load_prices(),
            database_url=url,
            github=lambda _repo: GitHubClient(fake.client()),
            work_dir=tmp_path / "runs",
            bot_login="ddra-app[bot]",
            wait_poll_s=2.0,
            ci_settle_s=0.0,
        )
    )
    DBOS(config=dbos_config(url, name="ddra-e2e-py"))
    DBOS.launch()
    try:
        yield fake, conn
    finally:
        DBOS.destroy()


def _until(what: str, cond: Callable[[], bool], timeout: float = 600) -> None:
    deadline = time.time() + timeout
    while not cond():
        if time.time() > deadline:
            raise AssertionError(f"timed out waiting for: {what}")
        time.sleep(0.5)


def test_a_script_runner_repair_is_proposed_with_the_notice_and_recorded(world: tuple[FakeGitHub, Conn]) -> None:
    fake, conn = world
    pr = fake.repo(REPO).pulls[1]
    run = runs.create(conn, repo=REPO, pr_number=1, head_sha=pr.head_sha, base_sha=fake.repo(REPO).branches["main"])
    assert run is not None
    with SetWorkflowID(run.run_id):
        handle = DBOS.start_workflow(pr_run, run.run_id)

    def proposal() -> str | None:
        for c in fake.repo(REPO).comments.get(1, []):
            if re.search(r"ddra:proposal run=\S+ sha=[0-9a-f]{64}", c.body):
                return c.body
        return None

    def ended() -> bool:
        found = runs.get(conn, run.run_id)
        return found is not None and found.state.value in ("NEEDS_HUMAN", "FAILED", "CANCELLED", "SUPERSEDED")

    _until("proposal comment or an ending", lambda: proposal() is not None or ended())
    body = proposal()
    if body is not None:  # end the run first, so a failed assertion below cannot leave it waiting at teardown
        fake.add_comment(1, "/ddra reject", user="maintainer", repo=REPO)
        DBOS.send(run.run_id, "rejected", WAKE_TOPIC)
    result = handle.get_result()
    assert body is not None, result
    assert outcomes.SCRIPT_RUNNER_NOTICE in body
    assert body.index(outcomes.SCRIPT_RUNNER_NOTICE) < body.index("#### Patch")
    assert result["state"] == "NEEDS_HUMAN", result
    rows = conn.execute("SELECT data FROM audit_events WHERE run_id = %s AND kind = 'transition'", (run.run_id,))
    datas = [r[0] if isinstance(r[0], dict) else json.loads(str(r[0])) for r in rows.fetchall()]
    verifying = [d for d in datas if d.get("to") == "VERIFYING"]
    assert verifying, datas
    assert verifying[0]["test_outcomes"] == outcomes.SCRIPT_RUNNER
    assert fake.journal.writes_of("commit") == []
