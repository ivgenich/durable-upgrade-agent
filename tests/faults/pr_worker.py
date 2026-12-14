"""Subprocess entry: run (or resume) the whole-PR workflow against the out-of-process fake, print the result.

python -m tests.faults.pr_worker <database_url> <fake_url> <run_id> <work_dir>
DDRA_FAILPOINT makes it SIGKILL itself at that point; the next start recovers the workflow from Postgres.
"""

import json
import sys
from pathlib import Path

import httpx
from dbos import DBOS, SetWorkflowID

from ddra.agent.mock_provider import MockProvider
from ddra.agent.pricing import PriceTable
from ddra.github.client import GitHubClient
from ddra.workflows import runtime
from ddra.workflows.dbos_setup import dbos_config
from ddra.workflows.pr_workflow import pr_run
from tests.faults.round_worker import PRICES, SCRIPT


def main() -> None:
    database_url, fake_url, run_id, work_dir = sys.argv[1:5]
    http = httpx.Client(timeout=5.0)
    runtime.configure(
        runtime.Runtime(
            provider=MockProvider(SCRIPT),
            prices=PriceTable.load(PRICES),
            database_url=database_url,
            github=lambda _repo: GitHubClient(http, api_url=fake_url),
            work_dir=Path(work_dir),
            bot_login="ddra-app[bot]",
            wait_poll_s=1.0,
            ci_settle_s=0.0,
        )
    )
    DBOS(config=dbos_config(database_url, name="ddra-test"))
    DBOS.launch()  # recovers a pending workflow left by a killed process
    with SetWorkflowID(run_id):
        handle = DBOS.start_workflow(pr_run, run_id)
    print(json.dumps(handle.get_result()))
    DBOS.destroy()


if __name__ == "__main__":
    main()
