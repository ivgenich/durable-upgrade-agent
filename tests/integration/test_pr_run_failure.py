"""An unexpected error inside a PR run ends it as FAILED, so the PR can get a new run (no Docker, no model)."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from dbos import DBOS, SetWorkflowID

from ddra.agent.mock_provider import MockProvider
from ddra.agent.pricing import PriceTable
from ddra.publish.ledger import Conn
from ddra.storage import runs
from ddra.workflows import runtime
from ddra.workflows.dbos_setup import dbos_config
from ddra.workflows.pr_workflow import pr_run
from ddra.workflows.states import State
from tests.helpers import PRICE_FILE

pytestmark = pytest.mark.integration
ROOT = Path(__file__).parents[2]


@pytest.fixture
def engine(conn: Conn, tmp_path: Path) -> Iterator[None]:
    i = conn.info
    url = f"postgresql://{i.user}:{i.password}@{i.host}:{i.port}/{i.dbname}"
    # No github factory: the first GitHub call raises RuntimeError, standing in for any bug.
    runtime.configure(
        runtime.Runtime(
            MockProvider([]),
            PriceTable.load(PRICE_FILE),
            url,
            work_dir=tmp_path / "runs",
        )
    )
    DBOS(config=dbos_config(url, name="ddra-fail-test"))
    DBOS.launch()
    try:
        yield
    finally:
        DBOS.destroy()


def test_crash_ends_failed_and_frees_the_pr(conn: Conn, engine: None) -> None:
    run = runs.create(conn, repo="acme/widget", pr_number=3, head_sha="h1", base_sha="b")
    assert run is not None
    conn.commit()
    with SetWorkflowID(run.run_id):
        result = DBOS.start_workflow(pr_run, run.run_id).get_result()
    assert result == {"state": "FAILED", "reason": "internal_error:RuntimeError"}
    ended = runs.get(conn, run.run_id)
    assert ended is not None
    assert ended.state is State.FAILED
    assert runs.create(conn, repo="acme/widget", pr_number=3, head_sha="h2", base_sha="b") is not None
