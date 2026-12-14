"""Subprocess entry: run (or resume) one repair round with the scripted model, print the result.

python -m tests.faults.round_worker <database_url> <workflow_id> <json RoundSpec>
DDRA_FAILPOINT makes it SIGKILL itself at that point; the next start recovers the workflow.
"""

import json
import sys

from dbos import DBOS, SetWorkflowID

from ddra.agent.mock_provider import MockProvider, final_turn, tool_turn
from ddra.agent.pricing import PriceTable
from ddra.workflows import runtime
from ddra.workflows.dbos_setup import dbos_config
from ddra.workflows.repair_round import repair_round
from tests.helpers import PRICE_FILE

SCRIPT = [
    tool_turn(("search_code", {"pattern": "oldFormat"})),
    tool_turn(("edit_file", {"path": "src/greet.js", "old_string": "fmt.oldFormat(", "new_string": "fmt.format("})),
    tool_turn(("run_tests", {})),
    final_turn("fmt 2.0 renamed oldFormat() to format(); I updated the one call in src/greet.js."),
]
PRICES = PRICE_FILE


def main() -> None:
    database_url, workflow_id, spec = sys.argv[1], sys.argv[2], json.loads(sys.argv[3])
    runtime.configure(runtime.Runtime(MockProvider(SCRIPT), PriceTable.load(PRICES), database_url))
    DBOS(config=dbos_config(database_url, name="ddra-test"))
    DBOS.launch()
    with SetWorkflowID(workflow_id):
        handle = DBOS.start_workflow(repair_round, spec)
    print(json.dumps(handle.get_result()))
    DBOS.destroy()


if __name__ == "__main__":
    main()
