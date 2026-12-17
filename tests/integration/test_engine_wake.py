"""A wake never starts a workflow: a run row whose workflow never started is left to the drainer's resume pass,
which checks the allowlist and the sandbox hold first (app/engine.py, app/drainer.py). The real DBOS engine."""

from collections.abc import Iterator
from typing import Any, cast

import pytest
from dbos import DBOS

from ddra.app.engine import DBOSEngine
from ddra.storage import inbox, runs
from ddra.storage.db import Conn
from ddra.storage.inbox_processor import drain
from ddra.workflows.dbos_setup import dbos_config
from tests.helpers import db_url
from tests.integration.test_inbox_allowlist import _allowed, _opened

pytestmark = pytest.mark.integration


@pytest.fixture
def engine(conn: Conn) -> Iterator[DBOSEngine]:
    DBOS(config=dbos_config(db_url(conn), name="ddra-wake-test"))
    DBOS.launch()
    try:
        yield DBOSEngine(cast(Any, None), cast(Any, None))  # launched above: settings and runtime are not used
    finally:
        DBOS.destroy()


def test_a_wake_for_a_never_started_run_of_an_unlisted_repo_starts_nothing(conn: Conn, engine: DBOSEngine) -> None:
    run = runs.create(conn, repo="old/repo", pr_number=3, head_sha="h1", base_sha="b1")
    assert run is not None
    conn.commit()
    inbox.store(conn, delivery_id="p-2", event="pull_request", payload=_opened("old/repo", head="h2"))
    started: list[str] = []
    done = drain(conn, started.append, engine.wake, allowed=_allowed)
    assert [(d.action, d.run_id) for d in done] == [("wake_run", run.run_id)]
    assert started == []
    assert DBOS.get_workflow_status(run.run_id) is None  # no workflow, so no model call and no proposal


def test_a_wake_for_a_missing_workflow_does_not_raise(engine: DBOSEngine) -> None:
    engine.wake("ddra:v1:acme/widget:3:never")
    assert DBOS.get_workflow_status("ddra:v1:acme/widget:3:never") is None
