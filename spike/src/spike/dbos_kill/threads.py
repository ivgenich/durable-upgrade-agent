"""How many OS threads do N workflows blocked in recv_async hold?"""

import asyncio
import threading
import time

from dbos import DBOS, SetWorkflowID

from spike.dbos_kill.settings import dbos_config
from spike.dbos_kill.workflow import waiter


async def probe(n: int = 30) -> dict[str, int]:
    DBOS(config=dbos_config())
    DBOS.launch()
    before = threading.active_count()
    ids = [f"probe-{int(time.time())}-{i}" for i in range(n)]
    handles = []
    for wf_id in ids:
        with SetWorkflowID(wf_id):
            handles.append(await DBOS.start_workflow_async(waiter))
    await asyncio.sleep(3)
    during = threading.active_count()
    for wf_id in ids:
        await DBOS.send_async(wf_id, "wake-up", topic="wake")
    for handle in handles:
        await handle.get_result()
    DBOS.destroy()
    return {"waiting_workflows": n, "threads_before": before, "threads_while_waiting": during}
