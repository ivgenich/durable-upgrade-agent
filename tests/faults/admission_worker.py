"""Subprocess entry: one drainer pass over waiting runs, with real DBOS and a small workflow in place of pr_run.

python -m tests.faults.admission_worker <database_url> <limit>
Each started workflow adds one row to admission_starts (made by the test) in its one step, so the table shows how
many times each run's workflow really ran. DDRA_FAILPOINT kills the process in the admission (app/drainer.py).
"""

import json
import sys
from dataclasses import dataclass

from dbos import DBOS, SetWorkflowID

from ddra.app.drainer import Drainer
from ddra.storage.db import connect
from ddra.workflows.dbos_setup import dbos_config

DATABASE_URL = sys.argv[1] if __name__ == "__main__" else ""


@DBOS.step()
def note_start(run_id: str) -> None:
    with connect(DATABASE_URL) as conn:
        # Idempotent: a step that ran but was not recorded before a kill runs again on recovery (DBOS steps run at
        # least once). The table holds which runs' workflows ran, one row each.
        conn.execute("INSERT INTO admission_starts (run_id) VALUES (%s) ON CONFLICT DO NOTHING", (run_id,))
        conn.commit()


@DBOS.workflow()
def noted_run(run_id: str) -> str:
    note_start(run_id)
    return run_id


@dataclass
class NotedEngine:
    def launch(self) -> None: ...

    def start(self, run_id: str) -> None:
        with SetWorkflowID(run_id):
            DBOS.start_workflow(noted_run, run_id)

    def wake(self, run_id: str) -> None: ...

    def status(self, run_id: str) -> str | None:
        found = DBOS.get_workflow_status(run_id)
        return None if found is None else str(found.status)

    def shutdown(self) -> None: ...


def main() -> None:
    limit = int(sys.argv[2])
    DBOS(config=dbos_config(DATABASE_URL, name="ddra-admission-test"))
    DBOS.launch()  # recovers a workflow a killed process left PENDING
    engine = NotedEngine()
    drainer = Drainer(DATABASE_URL, engine, max_active=limit)
    started = drainer.resume_active()
    drainer.run_once()
    with connect(DATABASE_URL) as conn:
        ids = [str(r[0]) for r in conn.execute("SELECT run_id FROM repair_runs WHERE NOT waiting").fetchall()]
    for run_id in ids:
        if engine.status(run_id) is not None:
            DBOS.retrieve_workflow(run_id).get_result()
    print(json.dumps({"resume_started": started}))
    DBOS.destroy()


if __name__ == "__main__":
    main()
