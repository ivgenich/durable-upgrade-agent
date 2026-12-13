"""Each live process gets its own DBOS executor id; a dead process's id is reused, so its work is recovered."""

import pytest

from ddra.publish.ledger import Conn
from ddra.workflows import dbos_setup
from ddra.workflows.dbos_setup import dbos_config, executor_id

pytestmark = pytest.mark.integration


def _url(conn: Conn) -> str:
    i = conn.info
    return f"postgresql://{i.user}:{i.password}@{i.host}:{i.port}/{i.dbname}"


def test_a_second_live_process_gets_another_id_and_a_restart_gets_the_dead_ones(
    conn: Conn, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("DBOS__VMID", raising=False)
    monkeypatch.setattr(dbos_setup, "TAKEOVER_GRACE_S", 0.3)
    url = _url(conn)
    first = executor_id(url, "svc")
    assert first == "svc-0"
    assert executor_id(url, "svc") == "svc-0"  # the same process configuring DBOS again keeps its slot
    first_lock, _ = dbos_setup._held.pop((url, "svc"))  # from here on, "another process" holds slot 0
    second = executor_id(url, "svc")
    assert second == "svc-1"  # it must not recover svc-0's in-flight workflows
    second_lock, _ = dbos_setup._held.pop((url, "svc"))
    first_lock.close()  # the first process dies: Postgres releases its slot
    assert executor_id(url, "svc") == "svc-0"  # its restart recovers its own workflows
    second_lock.close()
    dbos_setup._held.pop((url, "svc"))[0].close()


def test_dbos_vmid_overrides_the_slot(conn: Conn, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DBOS__VMID", "pinned")
    assert dbos_config(_url(conn), name="svc")["executor_id"] == "pinned"
