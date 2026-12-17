"""The instance lock (app/instance_lock.py) on real Postgres: one holder per database, released with its connection,
a lost lock reported by the watch."""

import os
import threading
import time

import psycopg
import pytest

from ddra.app import instance_lock
from ddra.app.instance_lock import InstanceLockHeldError, acquire
from ddra.storage import heartbeat
from ddra.storage.db import Conn
from tests.helpers import db_url

pytestmark = pytest.mark.integration


def test_a_second_holder_is_refused_until_the_holder_releases(conn: Conn) -> None:
    url = db_url(conn)
    holder = acquire(url)
    try:
        assert holder.held()
        with pytest.raises(InstanceLockHeldError, match="already holds the instance lock"):
            acquire(url)
    finally:
        holder.release()
    second = acquire(url)  # closing the connection dropped the lock
    second.release()


def test_the_refusal_names_the_running_service_from_its_heartbeat(conn: Conn) -> None:
    heartbeat.beat(conn, version="ddra-10", ingest="webhook", started=True)
    url = db_url(conn)
    holder = acquire(url)
    try:
        with pytest.raises(InstanceLockHeldError, match=f"pid {os.getpid()}, last beat"):
            acquire(url)
    finally:
        holder.release()


def test_the_lock_connection_uses_tcp_keepalives(conn: Conn) -> None:
    lock = acquire(db_url(conn))
    try:
        params = lock.conn.info.get_parameters()
        assert (params["keepalives"], params["keepalives_idle"]) == ("1", "30")
        assert (params["keepalives_interval"], params["keepalives_count"]) == ("10", "3")
    finally:
        lock.release()


def test_another_database_on_the_same_server_is_not_blocked(conn: Conn) -> None:
    admin_url = os.environ["DDRA_TEST_DATABASE_URL"]
    here = acquire(db_url(conn))
    try:
        there = acquire(admin_url)
        there.release()
    finally:
        here.release()


def test_a_lost_lock_is_reported_once_and_a_released_one_is_quiet(conn: Conn) -> None:
    url = db_url(conn)
    lost: list[str] = []
    fired = threading.Event()

    def on_lost(message: str) -> None:
        lost.append(message)
        fired.set()

    lock = acquire(url)
    lock.watch(interval_s=0.05, on_lost=on_lost)
    assert not fired.wait(0.3)  # held: nothing reported
    with psycopg.connect(url, autocommit=True) as admin:
        admin.execute("SELECT pg_terminate_backend(%s)", (lock.backend_pid,))  # Postgres drops the lock
    assert fired.wait(5.0)
    assert len(lost) == 1
    assert "instance lock lost" in lost[0]
    lock.release()
    acquire(url).release()  # free again

    quiet = acquire(url)
    quiet.watch(interval_s=0.05, on_lost=on_lost)
    quiet.release()
    time.sleep(0.3)
    assert len(lost) == 1


def test_pg_locks_matches_the_key_for_this_backend_only(conn: Conn) -> None:
    url = db_url(conn)
    lock = acquire(url)
    try:
        with psycopg.connect(url, autocommit=True) as other:
            row = other.execute(instance_lock.HELD_SQL, (lock.backend_pid, instance_lock.LOCK_NAME)).fetchone()
            assert row == (True,)
            mine = other.info.backend_pid
            row = other.execute(instance_lock.HELD_SQL, (mine, instance_lock.LOCK_NAME)).fetchone()
            assert row == (False,)
    finally:
        lock.release()
