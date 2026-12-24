"""ddra-serve and ddra-live on one database, in either order, each through its own launch code in its own process.

Found on a Linux server on 24 Dec 2026: DBOS 3.9 lets one application name use a workflow version, and the two
commands launched under different names, so whichever came second did not start."""

import os
import subprocess
import sys
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path

import psycopg
import pytest

from ddra.storage.db import Conn
from ddra.workflows import app_owner, dbos_setup

pytestmark = pytest.mark.integration
ROOT = Path(__file__).parents[2]

COMMON = """
import sys, types
from pathlib import Path
from ddra.agent.mock_provider import MockProvider
from ddra.agent.pricing import PriceTable
from ddra.workflows import dbos_setup, runtime
from tests.helpers import PRICE_FILE
dbos_setup.TAKEOVER_GRACE_S = 0.3
url = sys.argv[1]
rt = runtime.Runtime(MockProvider([]), PriceTable.load(PRICE_FILE), url, work_dir=Path(sys.argv[2]))
"""
SERVE = (
    COMMON
    + """
from ddra.app.engine import DBOSEngine
engine = DBOSEngine(types.SimpleNamespace(database_url=url), lambda _s: rt)
engine.launch()
print("serving", flush=True)
if len(sys.argv) > 3:  # the reaper's pass, as the drainer makes it
    import time
    from ddra.workflows.workflow_health import DBOSWorkflows
    reaper = DBOSWorkflows(url, live_grace_s=float(sys.argv[3]))
    while not (dead := reaper.recover_dead_executors()):
        time.sleep(0.1)
    print("recovered", *dead, flush=True)
sys.stdin.read()
engine.shutdown()
"""
)
LIVE = (
    COMMON
    + """
from ddra.live import run_pr
run_pr._prepare = lambda argv: (rt, url, "no-such-run")  # GitHub and the settings are left out: the run ends at once
sys.exit(run_pr.main([]))
"""
)
# The same command with a run that waits, and a slot check that comes sooner.
LIVE_WAITING = LIVE.replace(
    "sys.exit(",
    """
class Waiting:
    def get_result(self):
        print("serving", flush=True)
        sys.stdin.read()
run_pr.DBOS.start_workflow = lambda *a: Waiting()
run_pr.LIVE_WATCH_S = 0.1
sys.exit(""",
)
# As ddra-live launched until v0.8.0.
OLD_LIVE = (
    COMMON
    + """
from dbos import DBOS, SetWorkflowID
from ddra.workflows.pr_workflow import pr_run
runtime.configure(rt)
DBOS(config=dbos_setup.dbos_config(url, name="ddra-live"))
DBOS.launch()
with SetWorkflowID("old-run"):
    DBOS.start_workflow(pr_run, "old-run").get_result()
print("serving", flush=True)
sys.stdin.read()
DBOS.destroy()
"""
)


def _env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if not k.startswith(("DDRA_", "DBOS__"))} | {"PYTHONPATH": str(ROOT)}


def _argv(program: str, url: str, tmp_path: Path, *more: str) -> list[str]:
    return [sys.executable, "-c", program, url, str(tmp_path / "runs"), *more]


def _live(url: str, tmp_path: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(_argv(LIVE, url, tmp_path), env=_env(), capture_output=True, text=True, timeout=90)


@contextmanager
def _running(program: str, url: str, tmp_path: Path, *more: str) -> Iterator[subprocess.Popen[bytes]]:
    pipe = subprocess.PIPE
    with subprocess.Popen(_argv(program, url, tmp_path, *more), env=_env(), stdin=pipe, stdout=pipe, stderr=pipe) as p:
        assert p.stdin is not None
        assert p.stdout is not None
        assert p.stderr is not None
        try:
            while (line := p.stdout.readline()) != b"serving\n":
                if not line:
                    raise AssertionError(p.stderr.read().decode()[-1500:])
            yield p
        finally:
            p.stdin.close()
            p.wait(timeout=60)


@pytest.fixture
def url(conn: Conn) -> str:
    i = conn.info
    return f"postgresql://{i.user}:{i.password}@{i.host}:{i.port}/{i.dbname}"


def _owners(url: str) -> set[tuple[str, str]]:
    with psycopg.connect(url) as conn:
        rows = conn.execute(
            "SELECT 'version', application_name FROM dbos.application_versions"
            " UNION SELECT 'workflow', application_name FROM dbos.workflow_status"
        ).fetchall()
    return {(str(kind), str(name)) for kind, name in rows}


def _status(url: str, workflow_id: str) -> str:
    with psycopg.connect(url) as conn:
        row = conn.execute(
            "SELECT status FROM dbos.workflow_status WHERE workflow_uuid = %s", (workflow_id,)
        ).fetchone()
    assert row is not None
    return str(row[0])


def test_live_runs_beside_the_service(url: str, tmp_path: Path) -> None:
    with _running(SERVE, url, tmp_path):
        done = _live(url, tmp_path)
    assert done.returncode == 0, done.stderr[-1500:]
    assert "run no-such-run: running" in done.stdout


def test_the_service_starts_after_live_was_first(url: str, tmp_path: Path) -> None:
    done = _live(url, tmp_path)
    assert done.returncode == 0, done.stderr[-1500:]
    with _running(SERVE, url, tmp_path):
        assert _owners(url) == {("version", "ddra"), ("workflow", "ddra")}


def test_a_database_an_older_live_owns_is_moved_and_its_open_run_recovered(url: str, tmp_path: Path) -> None:
    with _running(OLD_LIVE, url, tmp_path):
        assert _owners(url) == {("version", "ddra-live"), ("workflow", "ddra-live")}
        with pytest.raises(app_owner.OldLiveRunningError, match="Stop it"):  # never under a live process
            app_owner.take_over(url)
    with psycopg.connect(url) as conn:  # as if it had been killed with its run open
        conn.execute("UPDATE dbos.workflow_status SET status = 'PENDING' WHERE workflow_uuid = 'old-run'")
    done = _live(url, tmp_path)
    assert done.returncode == 0, done.stderr[-1500:]
    with _running(SERVE, url, tmp_path):  # live took the old slot and its run; the service ends it if live could not
        deadline = time.monotonic() + 30
        while (status := _status(url, "old-run")) in ("PENDING", "ENQUEUED") and time.monotonic() < deadline:
            time.sleep(0.2)
    assert status in ("SUCCESS", "ERROR")
    assert _owners(url) == {("version", "ddra"), ("workflow", "ddra")}
    assert app_owner.take_over(url) is False  # nothing left to move


def test_live_exits_when_it_loses_its_slot(url: str, tmp_path: Path) -> None:
    """The service recovers its run soon after, and the run must not go on in both."""
    with _running(LIVE_WAITING, url, tmp_path) as live, psycopg.connect(url, autocommit=True) as conn:
        cut = conn.execute(  # Postgres drops the slot's connection, and its lock, while the process lives
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = current_database()"
            " AND application_name = 'ddra-executor-ddra-live'"
        ).fetchall()
        assert cut == [(True,)]
        assert live.wait(timeout=20) != 0


def test_the_service_recovers_a_dead_lives_run_after_the_grace_only(url: str, tmp_path: Path) -> None:
    assert _live(url, tmp_path).returncode == 0
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute("UPDATE dbos.workflow_status SET status = 'PENDING' WHERE workflow_uuid = 'no-such-run'")
        assert conn.execute("SELECT executor_id FROM dbos.workflow_status").fetchall() == [("ddra-live-0",)]
    with _running(SERVE, url, tmp_path, "2") as service:
        started = time.monotonic()
        assert service.stdout is not None
        assert service.stdout.readline() == b"recovered ddra-live-0\n"
        assert time.monotonic() - started > 1.5


def test_an_open_run_alone_is_moved_too(url: str, tmp_path: Path) -> None:
    """An older ddra-live that started during a move leaves its run behind under a version ddra owns."""
    assert _live(url, tmp_path).returncode == 0
    with psycopg.connect(url) as conn:
        conn.execute("UPDATE dbos.workflow_status SET status = 'PENDING', application_name = 'ddra-live'")
    assert app_owner.take_over(url) is True
    assert _owners(url) == {("version", "ddra"), ("workflow", "ddra")}


def test_two_processes_can_move_at_once(url: str, tmp_path: Path) -> None:
    with _running(OLD_LIVE, url, tmp_path):
        pass
    with ThreadPoolExecutor(4) as pool:
        moved = list(pool.map(app_owner.take_over, [url] * 4))
    assert sorted(moved) == [False, False, False, True]


def test_a_database_without_dbos_tables_is_left_alone(url: str) -> None:
    assert app_owner.take_over(url) is False
    defaults = dbos_setup.dbos_config.__kwdefaults__ or {}
    assert defaults["name"] == app_owner.APP_NAME
