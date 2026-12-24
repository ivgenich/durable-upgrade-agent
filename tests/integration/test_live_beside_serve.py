"""ddra-serve and ddra-live on one database, in either order, each through its own launch code in its own process.

Found on a Linux server on 24 Dec 2026: DBOS 3.9 lets one application name use a workflow version, and the two
commands launched under different names, so whichever came second did not start."""

import os
import subprocess
import sys
from collections.abc import Iterator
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


def _argv(program: str, url: str, tmp_path: Path) -> list[str]:
    return [sys.executable, "-c", program, url, str(tmp_path / "runs")]


def _live(url: str, tmp_path: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(_argv(LIVE, url, tmp_path), env=_env(), capture_output=True, text=True, timeout=90)


@contextmanager
def _running(program: str, url: str, tmp_path: Path) -> Iterator[None]:
    pipe = subprocess.PIPE
    with subprocess.Popen(_argv(program, url, tmp_path), env=_env(), stdin=pipe, stdout=pipe, stderr=pipe) as p:
        assert p.stdin is not None
        assert p.stdout is not None
        assert p.stderr is not None
        try:
            if p.stdout.readline() != b"serving\n":
                raise AssertionError(p.stderr.read().decode()[-1500:])
            yield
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
    assert "recovered pending work of dead executors: ddra-live-0" in done.stdout
    assert _owners(url) == {("version", "ddra"), ("workflow", "ddra")}
    assert app_owner.take_over(url) is False  # nothing left to move


def test_a_database_without_dbos_tables_is_left_alone(url: str) -> None:
    assert app_owner.take_over(url) is False
    defaults = dbos_setup.dbos_config.__kwdefaults__ or {}
    assert defaults["name"] == app_owner.APP_NAME
