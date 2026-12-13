"""The workflow under test: two steps, a durable wait for a wake message, one more step.

Each step body writes to the external ledger, so re-executions are visible outside DBOS.
"""

from dbos import DBOS

from spike.common import jsonl
from spike.dbos_kill.failpoints import failpoint
from spike.dbos_kill.settings import LEDGER, RECV_TIMEOUT_S


@DBOS.step()
async def step_one(wf: str) -> str:
    jsonl.append(LEDGER, "step_one", wf=wf)
    return "one"


@DBOS.step()
async def step_two(wf: str) -> str:
    jsonl.append(LEDGER, "step_two", wf=wf)
    failpoint("inside_step_two")  # side effect done, checkpoint not written yet
    return "two"


@DBOS.step()
async def step_three(wf: str, got: object) -> str:
    jsonl.append(LEDGER, "step_three", wf=wf, got=got)
    return "three"


@DBOS.workflow()
async def repair_like(wf: str) -> dict[str, object]:
    await step_one(wf)
    failpoint("between_one_and_two")
    await step_two(wf)
    jsonl.append(LEDGER, "recv_start", wf=wf)  # outside a step: replays on recovery
    msg = await DBOS.recv_async("wake", timeout_seconds=RECV_TIMEOUT_S)
    jsonl.append(LEDGER, "recv_end", wf=wf, msg=msg)
    await step_three(wf, msg)
    return {"done": True, "msg": msg}


@DBOS.workflow()
async def waiter() -> object:
    return await DBOS.recv_async("wake", timeout_seconds=60)
