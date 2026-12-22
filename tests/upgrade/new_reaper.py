"""Run with this tree's code: a service start at a given workflow version, up to the reaper's pass over active runs.

    python new_reaper.py <database_url> <fake_url> <run_id> <work_dir> <workflow_version>

DBOS launches at that version, the drainer's reaper runs twice (the second pass must post nothing more), and the
notice workflow it started for the run is awaited. Prints what it saw as JSON. The engine that would start new
workflows only records which runs it was asked to start, so nothing but the notice runs.
"""

import json
import sys
from pathlib import Path

from dbos import DBOS

from ddra.app import drainer
from ddra.workflows.notice_ids import notice_id
from ddra.workflows.workflow_health import DBOSWorkflows
from tests.app.test_service import StubEngine
from tests.integration import upgrade_worker as w


def main() -> None:
    url, fake_url, run_id, work_dir, version = sys.argv[1:6]
    w.configure(url, fake_url, Path(work_dir), version)
    vars(drainer)["APPLICATION_VERSION"] = version  # imported by name there
    DBOS.launch()
    engine = StubEngine()
    service = drainer.Drainer(url, engine, cleanup=lambda _run_id: None, workflows=DBOSWorkflows(url, w.NAME))
    service.resume_active()
    notice: object = DBOS.retrieve_workflow(notice_id(run_id)).get_result()
    service.resume_active()
    status = DBOS.get_workflow_status(run_id)
    assert status is not None
    print(json.dumps({"notice": notice, "workflow": status.status, "started": engine.started}))
    DBOS.destroy()


if __name__ == "__main__":
    main()
