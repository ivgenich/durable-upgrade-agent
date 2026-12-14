"""A PR run that errors after its run row already ended reports that ending, never a made-up FAILED."""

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
from ddra.workflows.run_steps import ended_state
from ddra.workflows.states import State
from tests.helpers import PRICE_FILE

pytestmark = pytest.mark.integration
ROOT = Path(__file__).parents[2]


@pytest.fixture
def engine(conn: Conn, tmp_path: Path) -> Iterator[None]:
    i = conn.info
    url = f"postgresql://{i.user}:{i.password}@{i.host}:{i.port}/{i.dbname}"
    # No github factory: the first GitHub call raises RuntimeError.
    runtime.configure(
        runtime.Runtime(
            MockProvider([]),
            PriceTable.load(PRICE_FILE),
            url,
            work_dir=tmp_path / "runs",
        )
    )
    DBOS(config=dbos_config(url, name="ddra-ended-test"))
    DBOS.launch()
    try:
        yield
    finally:
        DBOS.destroy()


def test_error_on_an_already_ended_run_returns_its_real_state(conn: Conn, engine: None) -> None:
    run = runs.create(conn, repo="acme/widget", pr_number=3, head_sha="h1", base_sha="b")
    assert run is not None
    runs.transition(conn, run.run_id, State.CANCELLED, reason="pr_closed")
    conn.commit()
    with SetWorkflowID(run.run_id):
        result = DBOS.start_workflow(pr_run, run.run_id).get_result()
    assert result == {"state": "CANCELLED", "reason": "pr_closed"}
    assert ended_state(run.run_id) == {"state": "CANCELLED", "reason": "pr_closed"}
    assert ended_state("no-such-run") is None
