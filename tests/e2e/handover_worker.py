"""Subprocess entry: run (or resume) the whole-PR workflow with a model that fixes the code but swallows errors.

python -m tests.e2e.handover_worker <database_url> <fake_url> <run_id> <work_dir>
The gates stop the patch (empty_catch_added) before any proposal, so the run hands over. DDRA_FAILPOINT makes the
process SIGKILL itself at that point; the next start recovers the workflow from Postgres.
"""

import json
import sys
from pathlib import Path

import httpx
from dbos import DBOS, SetWorkflowID

from ddra.agent.mock_provider import MockProvider, final_turn, tool_turn
from ddra.agent.pricing import PriceTable
from ddra.github.client import GitHubClient
from ddra.workflows import runtime
from ddra.workflows.dbos_setup import dbos_config
from ddra.workflows.pr_workflow import pr_run
from tests.helpers import PRICE_FILE

SWALLOW = "try {\n    return fmt.format(name);\n  } catch (e) {}"
OLD = "return fmt.oldFormat(name);"
SCRIPT = [
    tool_turn(("edit_file", {"path": "src/greet.js", "old_string": OLD, "new_string": SWALLOW})),
    final_turn("fmt 2.0 renamed oldFormat() to format(); I updated the call and guarded it."),
]  # fmt: skip


def main() -> None:
    database_url, fake_url, run_id, work_dir = sys.argv[1:5]
    http = httpx.Client(timeout=5.0)
    runtime.configure(
        runtime.Runtime(
            provider=MockProvider(SCRIPT),
            prices=PriceTable.load(PRICE_FILE),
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
