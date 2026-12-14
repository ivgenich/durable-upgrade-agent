"""A whole-PR run without Docker: the real workflow, steps and gates, the scripted model, the out-of-process fake
GitHub, and a fake sandbox whose `npm test` passes when greet.js calls the function vendor/fmt.js exports.

python -m tests.integration.upgrade_worker <database_url> <fake_url> <run_id> <work_dir> <application_version>

Also imported by the tests, to seed the fake and to set up the same process in-process (a version-B service).
"""

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import httpx
from dbos import DBOS, SetWorkflowID

from ddra.agent.mock_provider import MockProvider
from ddra.agent.pricing import PriceTable
from ddra.github.client import GitHubClient
from ddra.publish.ledger import Conn
from ddra.sandbox import checks
from ddra.sandbox.canonical_tree import CanonicalTree
from ddra.sandbox.checks import CheckResult
from ddra.storage import runs
from ddra.workflows import dbos_setup, runtime
from ddra.workflows.dbos_setup import dbos_config
from ddra.workflows.pr_workflow import pr_run
from tests.faults.humans import REPO, Maintainer
from tests.faults.round_worker import PRICES, SCRIPT
from tests.faults.test_pr_kill import _seed
from tests.helpers import db_url

NAME = "ddra-upgrade-test"
PR = 7


def _install(tree: CanonicalTree, *, snapshot_dir: Path, **_: object) -> CheckResult:
    snapshot_dir.mkdir(parents=True, exist_ok=True)
    tree.deps_snapshot = snapshot_dir
    return CheckResult(0, "added 0 packages", 0.01, False)


def _run_check(tree: CanonicalTree, **_: object) -> CheckResult:
    greet = tree.read("src/greet.js").content.decode()
    fmt = tree.read("vendor/fmt.js").content.decode()
    calls = "format" if "fmt.format(" in greet else "oldFormat" if "fmt.oldFormat(" in greet else None
    ok = calls is not None and f"function {calls}(" in fmt
    return CheckResult(0 if ok else 1, "1 passing" if ok else "TypeError: fmt.oldFormat is not a function", 0.01, False)


def fake_sandbox() -> dict[str, object]:
    """The attributes of ddra.sandbox.checks to replace (every caller goes through the module)."""
    return {"install": _install, "run_check": _run_check, "cleanup": lambda _run_id: None}


def configure(database_url: str, fake_url: str, work_dir: Path, version: str) -> None:
    """Runtime and DBOS for this process, at `version`. Call DBOS.launch() after."""
    dbos_setup.APPLICATION_VERSION = version  # read by dbos_config at call time
    for name, fn in fake_sandbox().items():
        setattr(checks, name, fn)
    http = httpx.Client(timeout=5.0)
    runtime.configure(
        runtime.Runtime(
            provider=MockProvider(SCRIPT),
            prices=PriceTable.load(PRICES),
            database_url=database_url,
            github=lambda _repo: GitHubClient(http, api_url=fake_url),
            work_dir=work_dir,
            bot_login="ddra-app[bot]",
            wait_poll_s=1.0,
            ci_settle_s=0.0,
        )
    )
    DBOS(config=dbos_config(database_url, name=NAME))


def main() -> None:
    database_url, fake_url, run_id, work_dir, version = sys.argv[1:6]
    configure(database_url, fake_url, Path(work_dir), version)
    DBOS.launch()  # recovers a pending workflow of this version left by a killed process
    with SetWorkflowID(run_id):
        handle = DBOS.start_workflow(pr_run, run_id)
    print(json.dumps(handle.get_result()))
    DBOS.destroy()


# --- test-side helpers -------------------------------------------------------------------------------------------


def seed_run(conn: Conn, fake_url: str) -> tuple[str, dict[str, str]]:
    pr = _seed(fake_url)
    run = runs.create(conn, repo=REPO, pr_number=PR, head_sha=pr["head"], base_sha=pr["base"])
    assert run is not None
    conn.commit()  # the worker is another process
    return run.run_id, pr


def spawn(conn: Conn, fake_url: str, run_id: str, work: Path, version: str, tag: str) -> subprocess.Popen[str]:
    argv = [sys.executable, "-m", "tests.integration.upgrade_worker", db_url(conn), fake_url, run_id, str(work)]
    argv.append(version)
    env = {k: v for k, v in os.environ.items() if k != "DDRA_FAILPOINT"}
    out, err = (work.parent / f"{tag}.out").open("w"), (work.parent / f"{tag}.err").open("w")
    return subprocess.Popen(argv, env=env, stdout=out, stderr=err, text=True)


def logs(work: Path, tag: str) -> str:
    return (work.parent / f"{tag}.out").read_text()[-2000:] + (work.parent / f"{tag}.err").read_text()[-3000:]


def state(conn: Conn, run_id: str) -> str:
    run = runs.get(conn, run_id)
    conn.commit()
    assert run is not None
    return run.state.value


def wait_state(conn: Conn, run_id: str, target: str, proc: subprocess.Popen[str] | None, timeout: float = 120) -> None:
    deadline = time.time() + timeout
    while (now := state(conn, run_id)) != target:
        assert proc is None or proc.poll() is None, f"worker exited in {now}"
        assert time.time() < deadline, f"run stuck in {now}, wanted {target}"
        time.sleep(0.2)


def kill_while_awaiting_approval(conn: Conn, run_id: str, proc: subprocess.Popen[str], work: Path, tag: str) -> None:
    try:
        wait_state(conn, run_id, "AWAITING_APPROVAL", proc)
        time.sleep(2.5)  # a few approval polls: the run is parked in its durable wait
    except AssertionError as exc:
        proc.kill()
        raise AssertionError(f"{exc}\n{logs(work, tag)}") from exc
    proc.send_signal(signal.SIGKILL)
    assert proc.wait(10) == -signal.SIGKILL


def finish(
    proc: subprocess.Popen[str], human: Maintainer, head: str, work: Path, tag: str, timeout: float = 120.0
) -> str:
    deadline = time.time() + timeout
    while proc.poll() is None:
        if time.time() > deadline:
            proc.kill()
            raise AssertionError(f"worker timed out:\n{logs(work, tag)}")
        human.step(head)
        time.sleep(0.3)
    assert proc.returncode == 0, logs(work, tag)
    return (work.parent / f"{tag}.out").read_text().strip().splitlines()[-1]


if __name__ == "__main__":
    main()
