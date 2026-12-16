"""R3-02 against a real Postgres: what counts as a lost connection, and a step's database block across one.

Postgres is reached through a forwarder (pg_proxy.py) that is cut for a few seconds: every connection dropped, new
ones refused, then service again, as in a Postgres restart, without touching the shared server. The repair round is
the real one (the integration suite's fake sandbox, a scripted model).
"""

import shutil
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import psycopg
import pytest
from dbos import DBOS, SetWorkflowID

from ddra.agent.mock_provider import MockProvider
from ddra.agent.provider import Turn
from ddra.sandbox import checks
from ddra.storage import spend
from ddra.storage.db import Conn
from ddra.storage.db_errors import is_connection_loss
from ddra.workflows import model_retry, pr_workflow, runtime
from ddra.workflows.db_retry import with_db
from ddra.workflows.dbos_setup import dbos_config
from ddra.workflows.pr_workflow import pr_run
from ddra.workflows.repair_round import repair_round
from tests.integration.pg_proxy import PgProxy
from tests.integration.test_repair_round import FIXTURE, PRICES, RUN_ID, SCRIPT, Sandbox, _priced

pytestmark = pytest.mark.integration


def _url(conn: Conn, *, port: int | None = None, user: str | None = None, password: str | None = None) -> str:
    i = conn.info
    return f"postgresql://{user or i.user}:{password or i.password}@127.0.0.1:{port or i.port}/{i.dbname}"


def _connect_error(url: str) -> psycopg.Error:
    with pytest.raises(psycopg.Error) as err:
        psycopg.connect(url, connect_timeout=5).close()
    return err.value


def test_configuration_errors_from_a_real_connect_are_final(conn: Conn) -> None:
    i = conn.info
    assert not is_connection_loss(_connect_error(_url(conn, password="wrong-password")))
    assert not is_connection_loss(_connect_error(_url(conn, user="nobody_ddra")))
    missing = f"postgresql://{i.user}:{i.password}@127.0.0.1:{i.port}/no_such_db_ddra"
    assert not is_connection_loss(_connect_error(missing))


def test_a_refused_connect_and_a_terminated_session_are_lost_connections(conn: Conn) -> None:
    proxy = PgProxy(conn.info.host, conn.info.port)
    url = _url(conn, port=proxy.port)
    proxy.close()
    assert is_connection_loss(_connect_error(url))
    with psycopg.connect(_url(conn)) as victim:
        pid = victim.info.backend_pid
        conn.execute("SELECT pg_terminate_backend(%s)", (pid,))
        conn.commit()
        with pytest.raises(psycopg.OperationalError) as err:
            victim.execute("SELECT 1")
        assert is_connection_loss(err.value)


def test_with_db_waits_out_a_cut_and_fails_fast_on_a_wrong_password(conn: Conn) -> None:
    proxy = PgProxy(conn.info.host, conn.info.port)
    try:
        url = _url(conn, port=proxy.port)
        proxy.cut(2.0)
        assert with_db(url, lambda c: c.execute("SELECT 41 + 1").fetchone()) == (42,)
        slept: list[float] = []
        with pytest.raises(psycopg.OperationalError, match="password authentication failed"):
            with_db(_url(conn, password="wrong-password"), lambda c: 1, sleep=slept.append)
        assert slept == []
    finally:
        proxy.close()


class BlipProvider:
    """Scripted, priced as sonnet. The first call 'restarts Postgres' while the model is answering."""

    model = "claude-sonnet-5-5"
    max_tokens = 16_000

    def __init__(self, proxy: PgProxy, cut_s: float, *, cut_on_call: bool = True) -> None:
        self.inner = MockProvider([_priced(t, 0.05) for t in SCRIPT])
        self.proxy, self.cut_s, self.cut_on_call, self.calls = proxy, cut_s, cut_on_call, 0

    def count_input_tokens(self, **_: Any) -> int:
        return 1000

    def complete(self, **kw: Any) -> Turn:
        self.calls += 1
        if self.calls == 1 and self.cut_on_call:
            self.proxy.cut(self.cut_s)
        return self.inner.complete(**kw)


@pytest.fixture
def world(conn: Conn, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[PgProxy, str, Path]]:
    proxy = PgProxy(conn.info.host, conn.info.port)
    url = _url(conn, port=proxy.port)
    conn.execute(
        "INSERT INTO repair_runs (run_id, repo, pr_number, initial_head_sha, base_sha, state)"
        " VALUES (%s, 'o/r', 1, 'h1', 'b1', 'REPAIRING')",
        (RUN_ID,),
    )
    conn.commit()
    sandbox = Sandbox()
    monkeypatch.setattr(checks, "install", sandbox.install)
    monkeypatch.setattr(checks, "run_check", sandbox.run_check)
    monkeypatch.setattr(checks, "cleanup", lambda run_id: None)  # no Docker in this test
    monkeypatch.setattr(model_retry, "BASE_DELAY_S", 0.001)
    DBOS(config=dbos_config(url, name="ddra-db-outage"))
    DBOS.launch()
    try:
        yield proxy, url, tmp_path
    finally:
        DBOS.destroy()
        proxy.close()


def _run_round(world: tuple[PgProxy, str, Path], provider: BlipProvider, monkeypatch: pytest.MonkeyPatch) -> Any:
    _proxy, url, tmp = world
    runtime.configure(runtime.Runtime(provider, PRICES, url, work_dir=tmp / "runs"))
    repo = tmp / "work" / "head"
    shutil.copytree(FIXTURE, repo)
    spec = {
        "run_id": RUN_ID,
        "repo_dir": str(repo),
        "snapshot_dir": str(tmp / "work" / "deps"),
        "image": "img",
        "test_cmd": "npm test",
        "package": "fmt",
        "old_version": "1.4.0",
        "new_version": "2.0.0",
    }
    # The real pr_run wrapper (its error handling and endings); its body is only the round.
    monkeypatch.setattr(pr_workflow, "_pr_run", lambda run_id, posted, seen: repair_round(spec))
    with SetWorkflowID(RUN_ID):
        return DBOS.start_workflow(pr_run, RUN_ID).get_result()


def _rows(conn: Conn) -> tuple[Any, ...]:
    state = conn.execute("SELECT state, reason_code FROM repair_runs WHERE run_id = %s", (RUN_ID,)).fetchone()
    usage = conn.execute(
        "SELECT count(*), count(DISTINCT call_key) FROM usage_records WHERE run_id = %s", (RUN_ID,)
    ).fetchone()
    conn.commit()
    assert state is not None
    assert usage is not None
    return state[0], state[1], usage[0], usage[1]


def test_a_two_second_outage_during_a_model_call_does_not_fail_the_run(
    world: tuple[PgProxy, str, Path], conn: Conn, monkeypatch: pytest.MonkeyPatch
) -> None:
    provider = BlipProvider(world[0], cut_s=2.0)
    result = _run_round(world, provider, monkeypatch)
    state, reason, usage_rows, call_keys = _rows(conn)
    assert state != "FAILED", (result, reason)
    assert usage_rows == provider.calls  # every paid call has its row, none twice
    assert call_keys == provider.calls


def _cut_in_settle(world: tuple[PgProxy, str, Path], *, commit_first: bool) -> Callable[[Conn, str], None]:
    """The first settle: optionally commit the usage row, then drop every connection before the block commits."""
    real = spend.settle
    done: list[bool] = []

    def settle(c: Conn, call_key: str) -> None:
        if not done:
            done.append(True)
            if commit_first:
                c.commit()  # the row landed, but the step will not hear so: as a commit whose answer was lost
            world[0].cut(1.0)
        real(c, call_key)

    return settle


@pytest.mark.parametrize("commit_first", [False, True], ids=["before-commit", "after-commit"])
def test_a_connection_lost_after_the_usage_insert_leaves_exactly_one_row(
    world: tuple[PgProxy, str, Path], conn: Conn, monkeypatch: pytest.MonkeyPatch, commit_first: bool
) -> None:
    monkeypatch.setattr(spend, "settle", _cut_in_settle(world, commit_first=commit_first))
    provider = BlipProvider(world[0], cut_s=0.0, cut_on_call=False)
    _run_round(world, provider, monkeypatch)
    state, reason, usage_rows, call_keys = _rows(conn)
    assert state != "FAILED", reason
    assert usage_rows == provider.calls  # the retried block wrote the same request id: no second row
    assert call_keys == provider.calls


def test_an_evidence_write_waits_out_a_cut_instead_of_dropping_the_record(conn: Conn, tmp_path: Path) -> None:
    from ddra.workflows import verify_steps

    conn.execute(
        "INSERT INTO repair_runs (run_id, repo, pr_number, initial_head_sha, base_sha, state)"
        " VALUES (%s, 'o/r', 1, 'h1', 'b1', 'VERIFYING')",
        (RUN_ID,),
    )
    conn.commit()
    proxy = PgProxy(conn.info.host, conn.info.port)
    try:
        runtime.configure(runtime.Runtime(MockProvider([]), PRICES, _url(conn, port=proxy.port), work_dir=tmp_path))
        proxy.cut(2.0)
        verify_steps.record_evidence(RUN_ID, "check_output", "patched", {"exit_code": 0})
    finally:
        proxy.close()
    row = conn.execute("SELECT content FROM evidence WHERE run_id = %s AND label = 'patched'", (RUN_ID,)).fetchone()
    conn.commit()
    assert row is not None
    assert row[0] == {"exit_code": 0}
