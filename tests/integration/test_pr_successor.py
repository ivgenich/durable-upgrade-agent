"""A run whose PR head moved ends SUPERSEDED and the new head gets its own run (no Docker, no model).

The new head's webhook was consumed as a wake for the old run, so without this the new head would never be repaired.
"""

import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from dbos import DBOS, SetWorkflowID

from ddra.agent.mock_provider import MockProvider
from ddra.agent.pricing import PriceTable
from ddra.github.client import GitHubClient
from ddra.publish.ledger import Conn
from ddra.storage import runs
from ddra.workflows import runtime
from ddra.workflows.dbos_setup import dbos_config
from ddra.workflows.pr_workflow import pr_run
from ddra.workflows.states import State
from tests.fakes import FakeGitHub
from tests.helpers import PRICE_FILE

pytestmark = pytest.mark.integration
ROOT = Path(__file__).parents[2]
REPO = "acme/widget"


@pytest.fixture
def fake(conn: Conn, tmp_path: Path) -> Iterator[FakeGitHub]:
    gh = FakeGitHub()
    # An unparseable title makes the successor stop at once (NEEDS_HUMAN) instead of starting a Docker repair.
    gh.seed_pr(REPO, number=5, title="Update docs")
    i = conn.info
    url = f"postgresql://{i.user}:{i.password}@{i.host}:{i.port}/{i.dbname}"
    runtime.configure(
        runtime.Runtime(
            MockProvider([]),
            PriceTable.load(PRICE_FILE),
            url,
            github=lambda _repo: GitHubClient(gh.client()),
            work_dir=tmp_path / "runs",
        )
    )
    DBOS(config=dbos_config(url, name="ddra-successor-test"))
    DBOS.launch()
    try:
        yield gh
    finally:
        DBOS.destroy()


def test_moved_head_supersedes_and_starts_a_run_for_the_new_head(conn: Conn, fake: FakeGitHub) -> None:
    old_head = fake.repo(REPO).pulls[5].head_sha
    new_head = fake.push_external(fake.repo(REPO).pulls[5].head_ref, repo=REPO).oid
    run = runs.create(conn, repo=REPO, pr_number=5, head_sha=old_head, base_sha=fake.repo(REPO).branches["main"])
    assert run is not None
    conn.commit()
    with SetWorkflowID(run.run_id):
        result = DBOS.start_workflow(pr_run, run.run_id).get_result()
    assert result["state"] == "SUPERSEDED"
    successor = runs.run_id_for(REPO, 5, new_head)
    assert result["successor"] == successor
    deadline = time.time() + 30
    while (r := runs.get(conn, successor)) is None or r.state is not State.NEEDS_HUMAN:
        assert time.time() < deadline, f"successor did not finish: {r}"
        time.sleep(0.2)
    assert r.reason_code in {"no_npm_lockfile", "no_bump_in_lockfile"}
