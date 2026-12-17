"""A run of the auto rule's route under DBOS, killed in a durable wait and recovered with other settings.

python -m tests.integration.auto_rule_worker <sqlite_url> <workflow_id> <setting> <canary_outcome> <dir> start|resume

The workflow calls the real wiring (workflows/auto_route.route with run_steps.policy_step) on recorded Python
pytest reports, with a stub deciding step and a stub publish step. `start` parks it in DBOS.recv and waits to be
killed. `resume` recovers it at DBOS.launch with DDRA_AUTO_RULE=<setting>, sends the wake, and prints the result or
the error type as JSON. SQLite system database: no Postgres, no Docker, no GitHub.
"""

import base64
import json
import sys
import time
from pathlib import Path
from typing import Any

from dbos import DBOS, SetWorkflowID

from ddra.agent.mock_provider import MockProvider
from ddra.core.config import AutoRule
from ddra.pricing import load_prices
from ddra.verification import outcomes
from ddra.workflows import auto_route, run_steps, runtime

TOKEN = "ef" * 12
CANARY = f"ddra_canary_{TOKEN}"
OUT = Path()
CANARY_OUTCOME = outcomes.FAILED


def _mark(name: str) -> None:
    with (OUT / name).open("a") as f:
        f.write("x\n")


@DBOS.step()
def checks_step() -> dict[str, Any]:
    tests = {outcomes.RUNNER_KEY: outcomes.INTACT, "tests.test_calc::test_add": outcomes.PASSED}
    return {"base": tests, "head": {**tests, "tests.test_calc::test_add": outcomes.FAILED}}


@DBOS.step()
def deciding_stub_step(*_: object) -> dict[str, Any]:
    _mark("deciding")
    report = {
        outcomes.RUNNER_KEY: outcomes.INTACT,
        "tests.test_calc::test_add": outcomes.PASSED,
        CANARY: CANARY_OUTCOME,
    }
    return {"exit_code": 1, "timed_out": False, "outcomes": report, "canary_token": TOKEN, "dropped": []}


@DBOS.step()
def publish_stub_step() -> None:
    _mark("published")


@DBOS.workflow()
def route_wf(run_id: str) -> dict[str, Any]:
    found = checks_step()
    policy, rule = auto_route.route(
        runtime.current(),
        run_id=run_id,
        route_status=outcomes.CHECKED,
        ecosystem="uv",
        test_cmd="python -m pytest -q",
        head_dir=str(OUT / "no-head"),
        patch={"src/calc.py": base64.b64encode(b"def add(a, b):\n    return a + b\n").decode()},
        sdists=[],
        base={"outcomes": found["base"]},
        head={"outcomes": found["head"]},
        deciding=deciding_stub_step,
        policy_step=run_steps.policy_step,
        edge_state="NOT RUN",  # Python: the release-notes gate runs for npm only
    )
    _mark("parked")
    DBOS.recv("go", timeout_seconds=600)
    if policy == "auto":
        publish_stub_step()
    return {"policy": policy, "rule": rule}


def main() -> None:
    global OUT, CANARY_OUTCOME
    url, wfid, setting, canary_outcome, out, mode = sys.argv[1:7]
    OUT, CANARY_OUTCOME = Path(out), canary_outcome
    rule: AutoRule = "pristine_canary" if setting == "pristine_canary" else "off"
    runtime.configure(
        runtime.Runtime(MockProvider([]), load_prices(), "unused", work_dir=OUT, push_policy="auto", auto_rule=rule)
    )
    DBOS(config={"name": "ddra-auto-rule-replay", "system_database_url": url, "application_version": "t1",
                 "executor_id": "local", "log_level": "WARNING"})  # fmt: skip
    DBOS.launch()  # `resume`: recovers the workflow the killed process left pending
    if mode == "start":
        with SetWorkflowID(wfid):
            DBOS.start_workflow(route_wf, wfid)
        while True:
            time.sleep(1)  # killed by the test
    DBOS.send(wfid, "go", "go")
    try:
        print(json.dumps({"result": DBOS.retrieve_workflow(wfid).get_result()}))
    except Exception as exc:
        print(json.dumps({"error": type(exc).__name__}))
    DBOS.destroy()


if __name__ == "__main__":
    main()
