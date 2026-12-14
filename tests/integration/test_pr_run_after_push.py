"""An unexpected error after our commit landed never ends FAILED: that would free the PR for a second write."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from dbos import DBOS, SetWorkflowID

from ddra.agent.mock_provider import MockProvider
from ddra.agent.pricing import PriceTable
from ddra.publish import ledger
from ddra.publish.ledger import Status
from ddra.storage import runs
from ddra.storage.db import Conn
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
    DBOS(config=dbos_config(url, name="ddra-after-push-test"))
    DBOS.launch()
    try:
        yield
    finally:
        DBOS.destroy()


def test_error_after_a_confirmed_commit_hands_over_with_the_sha(conn: Conn, engine: None) -> None:
    run = runs.create(conn, repo="acme/widget", pr_number=4, head_sha="h1", base_sha="b")
    assert run is not None
    for state in (State.PREFLIGHT, State.REPAIRING, State.VERIFYING, State.PUBLISHING, State.AWAITING_CI):
        runs.transition(conn, run.run_id, state)
    ledger.record_intent(
        conn, op_key=f"{run.run_id}:commit:1", run_id=run.run_id, repo="acme/widget", branch="b", parent_sha="h1"
    )
    ledger.set_status(conn, f"{run.run_id}:commit:1", Status.CONFIRMED, result_sha="c2")
    conn.commit()
    with SetWorkflowID(run.run_id):
        result = DBOS.start_workflow(pr_run, run.run_id).get_result()
    assert result == {"state": "NEEDS_HUMAN", "reason": "internal_error_after_push"}
    ended = runs.get(conn, run.run_id)
    assert ended is not None
    assert (ended.state, ended.reason_code) == (State.NEEDS_HUMAN, "internal_error_after_push")
