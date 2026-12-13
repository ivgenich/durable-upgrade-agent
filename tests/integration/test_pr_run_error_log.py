"""An unexpected error that ends a run is logged with its run id and exception type (and traceback)."""

import logging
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
from tests.helpers import db_url

pytestmark = pytest.mark.integration
ROOT = Path(__file__).parents[2]


@pytest.fixture
def engine(conn: Conn, tmp_path: Path) -> Iterator[None]:
    url = db_url(conn)
    # No github factory: the first GitHub call raises RuntimeError, standing in for any bug.
    prices = PriceTable.load(ROOT / "pricing" / "anthropic-2026-12-13.json")
    runtime.configure(runtime.Runtime(MockProvider([]), prices, url, work_dir=tmp_path / "runs"))
    DBOS(config=dbos_config(url, name="ddra-error-log-test"))
    DBOS.launch()
    try:
        yield
    finally:
        DBOS.destroy()


def test_internal_error_is_logged_with_run_id_and_type(
    conn: Conn, engine: None, caplog: pytest.LogCaptureFixture
) -> None:
    run = runs.create(conn, repo="acme/widget", pr_number=5, head_sha="h1", base_sha="b")
    assert run is not None
    conn.commit()
    with caplog.at_level(logging.ERROR, logger="ddra.workflows.pr_workflow"), SetWorkflowID(run.run_id):
        result = DBOS.start_workflow(pr_run, run.run_id).get_result()
    assert result == {"state": "FAILED", "reason": "internal_error:RuntimeError"}
    found = [r for r in caplog.records if r.name == "ddra.workflows.pr_workflow"]
    assert found, caplog.text
    assert run.run_id in found[0].getMessage()
    assert "RuntimeError" in found[0].getMessage()
    assert found[0].exc_info is not None  # the full traceback
