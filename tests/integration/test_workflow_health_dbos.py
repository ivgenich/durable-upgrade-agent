"""Item: the DBOS-backed health reader sees a workflow's version and idleness, and recovers a dead executor's work.

The old-version and dead-executor rows are made by editing DBOS's own status table, the only way to stage them."""

import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from dbos import DBOS, SetWorkflowID

from ddra.agent.mock_provider import MockProvider
from ddra.agent.pricing import PriceTable
from ddra.publish.ledger import Conn
from ddra.workflows import runtime
from ddra.workflows.dbos_setup import APPLICATION_VERSION, dbos_config
from ddra.workflows.pr_workflow import pr_run
from ddra.workflows.workflow_health import DBOSWorkflows
from tests.helpers import PRICE_FILE

pytestmark = pytest.mark.integration
ROOT = Path(__file__).parents[2]
NAME = "ddra-health-test"


@pytest.fixture
def url(conn: Conn, tmp_path: Path) -> Iterator[str]:
    i = conn.info
    db_url = f"postgresql://{i.user}:{i.password}@{i.host}:{i.port}/{i.dbname}"
    runtime.configure(
        runtime.Runtime(
            MockProvider([]),
            PriceTable.load(PRICE_FILE),
            db_url,
            work_dir=tmp_path / "runs",
        )
    )
    DBOS(config=dbos_config(db_url, name=NAME))
    DBOS.launch()
    try:
        yield db_url
    finally:
        DBOS.destroy()


def _finished(workflow_id: str) -> None:
    with SetWorkflowID(workflow_id):
        DBOS.start_workflow(pr_run, workflow_id).get_result()  # no such run: ends at once


def _stage(conn: Conn, workflow_id: str, *, version: str, executor: str, age_s: float) -> None:
    ms = int((time.time() - age_s) * 1000)
    conn.execute(
        "UPDATE dbos.workflow_status SET status = 'PENDING', application_version = %s, executor_id = %s,"
        " updated_at = %s, created_at = %s WHERE workflow_uuid = %s",
        (version, executor, ms, ms, workflow_id),
    )
    conn.execute(
        "UPDATE dbos.operation_outputs SET started_at_epoch_ms = %s, completed_at_epoch_ms = %s"
        " WHERE workflow_uuid = %s",
        (ms, ms, workflow_id),
    )
    conn.commit()


def test_info_reports_the_version_executor_and_idleness(conn: Conn, url: str) -> None:
    _finished("wf-old")
    _stage(conn, "wf-old", version="ddra-2", executor=f"{NAME}-9", age_s=3600)
    info = DBOSWorkflows(url, NAME).info("wf-old", idle_after_s=60)
    assert info is not None
    assert (info.status, info.app_version, info.executor_id) == ("PENDING", "ddra-2", f"{NAME}-9")
    assert info.idle_s is not None
    assert info.idle_s > 3000
    assert DBOSWorkflows(url, NAME).info("no-such-workflow", idle_after_s=60) is None


def test_a_dead_executors_pending_workflow_is_recovered(conn: Conn, url: str) -> None:
    _finished("wf-dead")
    _stage(conn, "wf-dead", version=APPLICATION_VERSION, executor=f"{NAME}-7", age_s=10)
    assert DBOSWorkflows(url, NAME).recover_dead_executors() == [f"{NAME}-7"]
    deadline = time.time() + 30
    while (status := DBOS.get_workflow_status("wf-dead")) is None or status.status != "SUCCESS":
        assert time.time() < deadline, f"not recovered: {status}"
        time.sleep(0.2)
