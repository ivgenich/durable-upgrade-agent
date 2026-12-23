"""Doctor's database session is read-only in Postgres itself, and its caps and queue lines read real rows through it."""

import dataclasses
from collections.abc import Iterator

import psycopg
import pytest

from ddra.admin.doctor import checks_queue, checks_spend
from ddra.admin.doctor.db_read import SESSION, open_read_only, schema_note
from ddra.storage import admission, runs
from ddra.storage.cap_room import CapGate
from ddra.storage.db import Conn
from ddra.storage.migrate import migrate
from ddra.storage.spend_scope import Cap
from tests.conftest import ADMIN_URL
from tests.unit.admin.doctor_fakes import facts, policy_file, settings

pytestmark = pytest.mark.integration

WRITES = [
    "INSERT INTO audit_events (kind) VALUES ('doctor')",
    "UPDATE repair_runs SET waiting = false",
    "DELETE FROM audit_events",
    "CREATE TABLE doctor_was_here (x int)",
    "TRUNCATE audit_events",
    "SELECT nextval('audit_events_id_seq')",
]


@pytest.fixture
def db(blank_db: str) -> Iterator[tuple[Conn, Conn]]:
    """(a normal connection to set rows up, doctor's read-only one)."""
    with psycopg.connect(blank_db) as rw:
        migrate(rw)
        ro = open_read_only(blank_db)
        try:
            yield rw, ro
        finally:
            ro.close()


@pytest.mark.parametrize("sql", WRITES)
def test_every_write_fails(db: tuple[Conn, Conn], sql: str) -> None:
    _, ro = db
    ro.execute("SELECT count(*) FROM repair_runs").fetchone()  # a read works, and the write below is in its txn
    with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
        ro.execute(sql)
    ro.rollback()


def test_read_only_holds_after_commit_and_rollback(db: tuple[Conn, Conn]) -> None:
    _, ro = db
    ro.commit()
    ro.rollback()
    row = ro.execute("SHOW default_transaction_read_only").fetchone()
    assert row == ("on",)
    with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
        ro.execute("INSERT INTO audit_events (kind) VALUES ('doctor')")
    ro.rollback()


def _spend(rw: Conn, repo: str, usd: float) -> None:
    run = runs.create(rw, repo=repo, pr_number=1, head_sha="h", base_sha="b")
    assert run is not None
    rw.execute(
        "INSERT INTO usage_records (call_key, request_id, run_id, model, input_tokens, output_tokens, usd,"
        " pricing_version) VALUES (%s, %s, %s, 'm', 0, 0, %s, 'v')",
        (f"{run.run_id}:paid", f"req-{run.run_id}", run.run_id, usd),
    )
    rw.commit()


def test_caps_line_reads_spend_through_the_read_only_session(db: tuple[Conn, Conn]) -> None:
    rw, ro = db
    _spend(rw, "Acme/Widget", 3.0)
    pol = policy_file({"Acme/Widget": {"daily_budget_usd": 3.0}})
    line = checks_spend.caps(facts(policy=pol, cfg=settings(repos=""), db=ro))
    assert line.status == "FAIL", line
    assert "repo acme/widget $3.00 of $3.00" in line.why
    roomy = policy_file({"Acme/Widget": {"daily_budget_usd": 9.0}})
    assert checks_spend.caps(facts(policy=roomy, cfg=settings(repos=""), db=ro)).status == "OK"


def test_queue_line_counts_waiting_runs(db: tuple[Conn, Conn]) -> None:
    rw, ro = db
    run = runs.create(rw, repo="Acme/Widget", pr_number=2, head_sha="h2", base_sha="b", waiting=True)
    assert run is not None
    rw.commit()
    line = checks_queue.queue(facts(cfg=settings(repos="acme/other"), db=ro))
    assert line.status == "WARN"
    assert "parked" in line.why
    assert checks_queue.queue(facts(db=ro)).why.startswith("1 active run(s), 1 waiting")


def test_queue_line_names_the_cap_that_holds_the_repos_runs(db: tuple[Conn, Conn]) -> None:
    rw, ro = db
    _spend(rw, "Acme/Widget", 3.0)
    for pr, repo in ((2, "Acme/Widget"), (3, "Acme/Widget"), (4, "acme/other")):
        assert runs.create(rw, repo=repo, pr_number=pr, head_sha="h", base_sha="b", waiting=True) is not None
    rw.commit()
    admission.admit(rw, 5, None, CapGate(lambda repo, _a: (Cap("all", 3.0),), 0.4, 0.8))
    line = checks_queue.queue(facts(db=ro))
    assert line.status == "WARN"
    assert "2 run(s) held by a daily cap (all runs 2)" in line.why
    assert "DDRA_MAX_ACTIVE_RUNS" not in line.why


def test_session_timeouts(db: tuple[Conn, Conn]) -> None:
    _, ro = db
    shown = {name: ro.execute(f"SHOW {name}").fetchone() for name in SESSION}
    ro.rollback()
    assert shown == {
        "default_transaction_read_only": ("on",),
        "statement_timeout": ("10s",),
        "lock_timeout": ("2s",),
        "idle_in_transaction_session_timeout": ("30s",),
    }


def test_a_held_lock_is_not_waited_for(db: tuple[Conn, Conn]) -> None:
    """The service holding a table lock never holds doctor up for long, nor doctor the service."""
    rw, ro = db
    rw.execute("LOCK TABLE repair_runs IN ACCESS EXCLUSIVE MODE")
    try:
        with pytest.raises(psycopg.errors.LockNotAvailable):
            ro.execute("SELECT count(*) FROM repair_runs")
    finally:
        ro.rollback()
        rw.rollback()


def test_schema_note_on_a_current_and_an_empty_database(db: tuple[Conn, Conn], blank_db: str) -> None:
    _, ro = db
    assert schema_note(ro, blank_db) == ""
    with psycopg.connect(ADMIN_URL or "", autocommit=True) as admin:
        admin.execute('CREATE DATABASE "ddra_doctor_empty"')
    url = blank_db.rsplit("/", 1)[0] + "/ddra_doctor_empty"
    try:
        empty = open_read_only(url)
        note = schema_note(empty, url)
        empty.close()
    finally:
        with psycopg.connect(ADMIN_URL or "", autocommit=True) as admin:
            admin.execute('DROP DATABASE IF EXISTS "ddra_doctor_empty" WITH (FORCE)')
    assert note.endswith(" migrations pending")
    assert "newer" not in note
    line = checks_spend.caps(dataclasses.replace(facts(db=ro), schema_note=note))
    assert line.status == "WARN"
    assert "ddra-admin migrate" in line.fix
