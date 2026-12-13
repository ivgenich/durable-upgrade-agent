"""One service process: launch DBOS (which recovers pending workflows), start or attach, await."""

import asyncio

from dbos import DBOS, SetWorkflowID

from spike.common import jsonl
from spike.dbos_kill.failpoints import armed, failpoint
from spike.dbos_kill.settings import KILL_DURING_RECV_AFTER_S, LEDGER, dbos_config
from spike.dbos_kill.workflow import repair_like


async def run(wf_id: str) -> None:
    DBOS(config=dbos_config())
    DBOS.launch()
    jsonl.append(LEDGER, "worker_up", wf=wf_id)
    with SetWorkflowID(wf_id):
        handle = await DBOS.start_workflow_async(repair_like, wf_id)
    if armed("during_recv"):
        await asyncio.sleep(KILL_DURING_RECV_AFTER_S)
        failpoint("during_recv")
    result = await handle.get_result()
    jsonl.append(LEDGER, "result", wf=wf_id, result=result)
    DBOS.destroy()
