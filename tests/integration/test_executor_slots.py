"""Item: the executor slot's connection keeps TCP keepalives, a lost slot is noticed, and a dead slot is found."""

import threading

import psycopg
import pytest

from ddra.storage.db import Conn
from ddra.workflows import dbos_setup
from ddra.workflows.dbos_setup import dead_executors, executor_alive, executor_id, slot_held, start_slot_watch

pytestmark = pytest.mark.integration


def _url(conn: Conn) -> str:
    i = conn.info
    return f"postgresql://{i.user}:{i.password}@{i.host}:{i.port}/{i.dbname}"


@pytest.fixture
def slot(conn: Conn, monkeypatch: pytest.MonkeyPatch) -> tuple[str, psycopg.Connection[object]]:
    monkeypatch.delenv("DBOS__VMID", raising=False)
    monkeypatch.setattr(dbos_setup, "TAKEOVER_GRACE_S", 0.2)
    url = _url(conn)
    assert executor_id(url, "svc") == "svc-0"
    return url, dbos_setup._held[(url, "svc")][0]


def test_the_lock_connection_uses_tcp_keepalives(slot: tuple[str, psycopg.Connection[object]]) -> None:
    url, lock_conn = slot
    params = lock_conn.info.get_parameters()
    assert (params["keepalives"], params["keepalives_idle"]) == ("1", "30")
    assert (params["keepalives_interval"], params["keepalives_count"]) == ("10", "3")
    assert (params["tcp_user_timeout"], params["application_name"]) == ("60000", "ddra-executor-svc")
    assert lock_conn.execute("SELECT current_setting('tcp_keepalives_idle')").fetchone() == ("30",)
    dbos_setup._held.pop((url, "svc"))[0].close()


def test_pg_locks_shows_the_slot_for_any_hash_sign(conn: Conn) -> None:
    with psycopg.connect(_url(conn), autocommit=True) as c:
        for slot in range(12):  # hashtext() is negative for some names: the bigint split must still match
            c.execute("SELECT pg_advisory_lock(hashtext(%s))", (dbos_setup._lock_name("svc", slot),))
            assert slot_held(c, "svc", slot)
        assert not slot_held(c, "svc", 40)


def test_a_lost_slot_is_reported_and_a_stopped_watch_is_quiet(
    conn: Conn, slot: tuple[str, psycopg.Connection[object]]
) -> None:
    url, lock_conn = slot
    lost: list[str] = []
    fired = threading.Event()

    def on_lost(message: str) -> None:
        lost.append(message)
        fired.set()

    stop = start_slot_watch(url, "svc", interval_s=0.05, on_lost=on_lost)
    assert stop is not None
    assert not fired.wait(0.3)  # healthy: nothing reported
    pid = lock_conn.info.backend_pid
    with psycopg.connect(url, autocommit=True) as admin:
        admin.execute("SELECT pg_terminate_backend(%s)", (pid,))  # Postgres drops the slot's lock
    assert fired.wait(5.0)
    assert "svc-0" in lost[0]
    stop.set()
    dbos_setup._held.pop((url, "svc"))
    assert start_slot_watch(url, "svc") is None  # no slot held: nothing to watch


def test_a_check_that_gets_no_answer_counts_as_lost(
    slot: tuple[str, psycopg.Connection[object]], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A path that is open on our side only: the query never returns and never fails."""
    url, lock_conn = slot
    hang = threading.Event()
    monkeypatch.setattr(dbos_setup, "slot_held", lambda *_a: hang.wait())
    lost: list[str] = []
    fired = threading.Event()

    def on_lost(message: str) -> None:
        lost.append(message)
        fired.set()

    start_slot_watch(url, "svc", interval_s=0.05, timeout_s=0.2, on_lost=on_lost)
    assert fired.wait(5.0)
    assert "no answer" in lost[0]
    hang.set()
    dbos_setup._held.pop((url, "svc"))
    lock_conn.close()


def test_a_dead_executors_free_slot_is_found_and_a_live_one_is_not(
    conn: Conn, slot: tuple[str, psycopg.Connection[object]]
) -> None:
    url, _ = slot
    with psycopg.connect(url, autocommit=True) as other:  # a live second process holding slot 1
        other.execute("SELECT pg_advisory_lock(hashtext(%s))", (dbos_setup._lock_name("svc", 1),))
        found = dead_executors(url, "svc", ["svc-0", "svc-1", "svc-2", "local", "other-3"])
        assert found == ["svc-2"]  # never our own id, never a live slot, never a foreign id
        assert executor_alive(url, "svc", "svc-1")
        assert not executor_alive(url, "svc", "svc-2")
        assert not executor_alive(url, "svc", "svc-0")  # our own id: no other process runs it
    assert dead_executors(url, "svc", ["svc-1"]) == ["svc-1"]  # its process died: slot free, and released again
    assert dead_executors(url, "svc", ["svc-1"]) == ["svc-1"]
    dbos_setup._held.pop((url, "svc"))[0].close()
