"""The check right before the push (pr_workflow._publish_blocker) under DBOS, killed after it and recovered.

python -m tests.integration.author_replay_worker <sqlite_url> <workflow_id> <dir> start-old|start-new|resume

`start-old` records pr_head_step's output as it was before v0.5.0 (no `author_ok`); `start-new` runs the real step on
a PR whose bot is not on the list. Both then park and wait to be killed. `resume` recovers the run with the real step
and a GitHub that must not be asked, and prints the result. SQLite system database: no Postgres, no Docker.
"""

import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from dbos import DBOS, SetWorkflowID

from ddra.agent.mock_provider import MockProvider
from ddra.pricing import load_prices
from ddra.workflows import pr_steps, pr_workflow, runtime

OUT = Path()
PULL = {
    "user": {"login": "acme-updates[bot]", "type": "Bot"},
    "head": {"sha": "h1"},
    "state": "open",
    "mergeable": True,
}


@DBOS.step(name=pr_steps.pr_head_step.__qualname__)
def old_pr_head_step(repo: str, pr: int) -> dict[str, Any]:
    return {"head": "h1", "state": "open", "merged": False, "auto_merge": False, "conflict": False}


@DBOS.workflow()
def push_wf() -> dict[str, Any]:
    blocked = pr_workflow._publish_blocker("acme/widget", 1)
    (OUT / "parked").touch()
    DBOS.recv("go", timeout_seconds=600)
    return {"blocked": None if blocked is None else blocked[1]}


def _no_github(_path: str) -> Any:
    raise AssertionError("the replay must use the recorded answer")


def main() -> None:
    global OUT
    url, wfid, out, mode = sys.argv[1:5]
    OUT = Path(out)
    get: Any = _no_github if mode == "resume" else lambda _path: PULL
    github: Any = lambda _repo: SimpleNamespace(get=get)  # noqa: E731
    runtime.configure(runtime.Runtime(MockProvider([]), load_prices(), "unused", github=github, work_dir=OUT))
    if mode == "start-old":
        pr_steps.pr_head_step = old_pr_head_step
    DBOS(config={"name": "ddra-author-replay", "system_database_url": url, "application_version": "t1",
                 "executor_id": "local", "log_level": "WARNING"})  # fmt: skip
    DBOS.launch()  # `resume`: recovers the workflow the killed process left pending
    if mode != "resume":
        with SetWorkflowID(wfid):
            DBOS.start_workflow(push_wf)
        while True:
            time.sleep(1)  # killed by the test
    DBOS.send(wfid, "go", "go")
    try:
        print(json.dumps(DBOS.retrieve_workflow(wfid).get_result()))
    except Exception as exc:
        print(json.dumps({"error": type(exc).__name__}))
    DBOS.destroy()


if __name__ == "__main__":
    main()
