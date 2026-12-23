"""Approval records against Postgres: which pushed runs get one, from what rows, once each, and what prune, purge-repo
and the audit export do with them."""

import base64
import inspect
import io
import json
import logging
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import psycopg
import pytest
from cryptography.hazmat.primitives.serialization import load_pem_public_key

from ddra.admin.audit_export import AuditExport
from ddra.admin.cli import main
from ddra.admin.purge_rows import RepoRows
from ddra.approval import decision
from ddra.approval.decision import Decision
from ddra.attest import facts, keys, records, signer, verify
from ddra.attest.keys import SigningKey
from ddra.attest.signer import Signer
from ddra.core.config import Settings
from ddra.github.errors import UnclearResponseError
from ddra.publish import ledger
from ddra.publish.ledger import Status
from ddra.storage import evidence, prune, runs
from ddra.storage.db import Conn, connect
from ddra.storage.lock_conn import connect_for_lock
from ddra.workflows import github_steps, runtime
from tests.attest_seed import COMMIT, HEAD, IMAGE, REPO, contents, seed_push
from tests.helpers import db_url

pytestmark = pytest.mark.integration


@pytest.fixture
def key(tmp_path: Path) -> SigningKey:
    return keys.generate(tmp_path / "k.pem")


def _good(envelope: dict[str, Any], *signing: SigningKey) -> verify.Checked:
    public: dict[str, Any] = {k.key_id: load_pem_public_key(k.public_pem().encode()) for k in signing}
    return verify.check(json.dumps(envelope).encode(), public)


def _reasons(conn: Conn, run_id: str) -> list[str]:
    rows = conn.execute(
        "SELECT data->>'reason' FROM audit_events WHERE run_id = %s AND kind = %s", (run_id, records.SKIPPED)
    ).fetchall()
    conn.commit()
    return [str(r[0]) for r in rows]


def _envelopes(conn: Conn, run_id: str) -> list[dict[str, Any]]:
    found = records.envelopes(conn, run_id)
    conn.commit()
    return found


def test_a_pushed_run_gets_one_good_record(conn: Conn, key: SigningKey) -> None:
    run_id = seed_push(conn)
    service = Signer(db_url(conn), key)
    assert service.run_once() == 1
    assert service.run_once() == 0
    (envelope,) = _envelopes(conn, run_id)
    found = _good(envelope, key)
    assert found.good, found.problems
    s = found.statement
    assert s is not None
    assert (s.run_id, s.repo, s.pr_number, s.approved_head, s.commit) == (run_id, REPO, 7, HEAD, COMMIT)
    assert (s.approver, s.approver_id, s.comment_id) == ("maintainer", 41, 1234)
    rows = {(e.kind, e.label): e.sha256 for e in evidence.for_run(conn, run_id)}
    assert {(k, label): sha for k, label, sha in s.evidence} == rows
    text = json.dumps(envelope)
    assert "a secret test name" not in text


def test_the_key_is_in_no_row_and_no_log(
    conn: Conn, key: SigningKey, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    seed_push(conn)
    caplog.set_level(logging.DEBUG)
    Signer(db_url(conn), key).run_once()
    secret = (tmp_path / "k.pem").read_text().splitlines()[1]
    row = conn.execute("SELECT string_agg(data::text, '') FROM audit_events").fetchone()
    assert row is not None
    assert secret not in str(row[0])
    assert "PRIVATE" not in str(row[0])
    assert secret not in caplog.text


GAPS: list[tuple[str, dict[str, Any], str]] = [
    ("before v0.7.0", {"approval": {}}, "not recorded in full"),
    ("no user id", {"approval": {"approved_by": "m", "approved_by_id": None, "approval": "comment 1"}}, "not recorded"),
    ("no comment", {"approval": {"approved_by": "m", "approved_by_id": 4, "approval": ""}}, "not recorded in full"),
    ("auto", {"approval": {"approved_by": None, "policy": "auto"}}, "no person approved it"),
    ("no patch row", {"without": (("patch", "patch"),)}, "evidence was not written: patch/patch"),
    ("no check row", {"without": (("check_output", "head"),)}, "evidence was not written: check_output/head"),
]


@pytest.mark.parametrize(("args", "why"), [g[1:] for g in GAPS], ids=[g[0] for g in GAPS])
def test_a_run_that_lacks_something_gets_no_record_and_the_reason_once(
    conn: Conn, key: SigningKey, caplog: pytest.LogCaptureFixture, args: dict[str, Any], why: str
) -> None:
    run_id = seed_push(conn, **args)
    service = Signer(db_url(conn), key)
    assert [service.run_once(), service.run_once()] == [0, 0]
    assert _envelopes(conn, run_id) == []
    (reason,) = _reasons(conn, run_id)
    assert why in reason
    assert sum(why in r.getMessage() for r in caplog.records) == 1


@pytest.mark.parametrize(
    ("change", "why"),
    [
        ("UPDATE evidence SET content = content || '{\"exit_code\": 5}' WHERE label = 'patched'", "its own sha256"),
        (
            "UPDATE audit_events SET data = data || '{\"patch_sha256\": \"x\"}' WHERE data->>'to' = 'PUBLISHING'",
            "agree",
        ),
        ("UPDATE action_ledger SET parent_sha = NULL", "does not match the run"),
        ("UPDATE action_ledger SET parent_sha = repeat('d', 40)", "do not fit a record"),
        ("UPDATE action_ledger SET repo = 'acme/other'", "does not match the run"),
        (
            "INSERT INTO audit_events (run_id, kind, data) SELECT run_id, kind, data FROM audit_events"
            " WHERE data->>'to' = 'PUBLISHING'",
            "two approvals",
        ),
    ],
)
def test_rows_that_do_not_agree_are_not_signed(conn: Conn, key: SigningKey, change: str, why: str) -> None:
    run_id = seed_push(conn)
    conn.execute(change)
    conn.commit()
    assert Signer(db_url(conn), key).run_once() == 0
    assert why in _reasons(conn, run_id)[0]


def test_evidence_without_the_image_says_so(conn: Conn, key: SigningKey) -> None:
    """A run whose checks ran under v0.7.0."""
    run_id = seed_push(conn, without=(("check_output", "patched"),))
    old = {k: v for k, v in contents({})[("check_output", "patched")].items() if k != "image"}
    evidence.record(conn, run_id, "check_output", "patched", old)
    conn.commit()
    assert Signer(db_url(conn), key).run_once() == 1
    said = json.loads(base64.b64decode(_envelopes(conn, run_id)[0]["payload"]))
    assert said["predicate"]["checkImage"] is None
    assert IMAGE not in json.dumps(said)


@pytest.mark.parametrize("status", [Status.INTENT, Status.UNKNOWN, Status.REJECTED, Status.NEEDS_HUMAN])
def test_a_push_that_is_not_certain_has_no_record_until_it_is(conn: Conn, key: SigningKey, status: Status) -> None:
    run_id = seed_push(conn, status=status)
    service = Signer(db_url(conn), key)
    assert service.run_once() == 0
    assert _reasons(conn, run_id) == []  # nothing is decided yet
    ledger.set_status(conn, f"{run_id}:commit:1", Status.CONFIRMED, result_sha=COMMIT)  # a later reconcile found it
    conn.commit()
    assert service.run_once() == 1
    assert _good(_envelopes(conn, run_id)[0], key).good


def test_an_interrupted_pass_leaves_whole_records_and_the_next_does_the_rest(
    conn: Conn, key: SigningKey, monkeypatch: pytest.MonkeyPatch
) -> None:
    ids = [seed_push(conn, n, head=f"{n:040x}") for n in (1, 2, 3)]
    keep, calls = records.keep, []

    def dies(*args: Any) -> None:
        calls.append(1)
        if len(calls) == 2:
            raise psycopg.OperationalError("the connection is lost")
        keep(*args)

    monkeypatch.setattr(records, "keep", dies)
    with pytest.raises(psycopg.OperationalError):
        Signer(db_url(conn), key).run_once()
    assert [len(_envelopes(conn, i)) for i in ids] == [1, 0, 0]
    assert Signer(db_url(conn), key).run_once() == 2
    assert [len(_envelopes(conn, i)) for i in ids] == [1, 1, 1]


def test_two_passes_at_once_make_one_record_each(conn: Conn, key: SigningKey) -> None:
    ids = [seed_push(conn, n, head=f"{n:040x}") for n in range(1, 9)]
    start = threading.Barrier(4)
    made: list[int] = []

    def one() -> None:
        service = Signer(db_url(conn), key)
        start.wait()
        made.extend(service.run_once() for _ in range(5))

    threads = [threading.Thread(target=one) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sum(made) == 8
    assert [len(_envelopes(conn, i)) for i in ids] == [1] * 8


def test_a_pass_skips_and_the_command_waits_while_another_holds_the_lock(conn: Conn, key: SigningKey) -> None:
    run_id = seed_push(conn)
    with connect_for_lock(db_url(conn), "other") as held:
        held.execute("SELECT pg_advisory_lock(hashtext(%s))", (signer.LOCK,))
        assert Signer(db_url(conn), key).run_once() == 0
        with pytest.raises(signer.BusyError):
            signer.sign_now(db_url(conn), key, [run_id], wait_s=0.3)
    assert signer.sign_now(db_url(conn), key, [run_id])[0].made


def test_one_odd_run_does_not_stop_the_others(
    conn: Conn, key: SigningKey, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    odd, fine = (seed_push(conn, n, head=f"{n:040x}") for n in (1, 2))
    real = facts.read

    def read(conn: Conn, run_id: str) -> Any:
        if run_id == odd:
            raise RuntimeError("text of a row")
        return real(conn, run_id)

    monkeypatch.setattr(facts, "read", read)
    service = Signer(db_url(conn), key)
    assert [service.run_once(), service.run_once()] == [1, 0]
    assert len(_envelopes(conn, fine)) == 1
    assert "text of a row" not in caplog.text
    assert sum("tried again after a restart" in r.getMessage() for r in caplog.records) == 1


def test_an_old_push_is_signed_only_when_asked(conn: Conn, key: SigningKey) -> None:
    run_id = seed_push(conn)
    conn.execute("UPDATE action_ledger SET updated_at = now() - interval '8 days'")
    conn.commit()
    assert Signer(db_url(conn), key).run_once() == 0
    assert signer.sign_now(db_url(conn), key, [run_id])[0].made


# --- The commands ---


def _admin(conn: Conn, *args: object, key_file: Path | None = None) -> tuple[int, str]:
    out = io.StringIO()
    cfg = Settings(database_url=db_url(conn), attest_key_path=key_file)
    return main(["attest", *map(str, args)], settings=lambda: cfg, out=out), out.getvalue()


def test_sign_export_verify_and_a_change_of_the_key(
    conn: Conn, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run_id = seed_push(conn)
    bare = seed_push(conn, 8, head="8" * 40, without=(("patch", "patch"),))
    old, new = tmp_path / "old.pem", tmp_path / "new.pem"
    signing = keys.generate(old), keys.generate(new)
    pubs = [tmp_path / "old.pub", tmp_path / "new.pub"]
    for pub, k in zip(pubs, signing, strict=True):
        pub.write_text(k.public_pem())
    assert _admin(conn, "sign", run_id)[0] == 1  # no key is set
    assert _admin(conn, "export", run_id)[0] == 1
    assert "was not signed yet" in capsys.readouterr().err
    code, said = _admin(conn, "sign", "--repo", "Acme/Widget", key_file=old)
    assert code == 0
    assert f"{run_id}: signed" in said
    assert f"{bare}: not signed: evidence was not written: patch/patch" in said
    assert "already" in _admin(conn, "sign", run_id, key_file=old)[1]
    assert _admin(conn, "sign", bare, key_file=old)[0] == 1

    assert _admin(conn, "sign", run_id, key_file=new)[0] == 0  # after a leak: the same facts under the new key
    file = tmp_path / "records.jsonl"
    code, said = _admin(conn, "export", "--repo", REPO, "--out", file)
    assert (code, said) == (0, "")
    assert file.stat().st_mode & 0o777 == 0o600
    assert f"{bare}: no record: evidence was not written" in capsys.readouterr().err
    assert _admin(conn, "export", "--repo", REPO, "--out", file)[0] == 1  # never over a file
    assert len(file.read_text().splitlines()) == 2
    assert _admin(conn, "export", "--repo", REPO)[1] == file.read_text()
    assert _admin(conn, "verify", file, "--key", pubs[0], "--key", pubs[1])[0] == 0
    code, said = _admin(conn, "verify", file, "--key", pubs[1])  # the old key is not trusted any more
    assert code == 1
    assert "1 of 2 records are good" in said


def test_export_of_an_unknown_run_or_a_bad_name(conn: Conn, capsys: pytest.CaptureFixture[str]) -> None:
    assert _admin(conn, "export", "nope")[0] == 1
    assert "there is no such run" in capsys.readouterr().err
    assert _admin(conn, "export", "--repo", "nope")[0] == 2


# --- prune, purge-repo and the audit export ---


def _end(conn: Conn, run_id: str) -> None:
    conn.execute(
        "UPDATE repair_runs SET terminal = true, state = 'NEEDS_HUMAN', updated_at = now() - interval '2 days'"
        " WHERE run_id = %s",
        (run_id,),
    )
    conn.commit()


def test_prune_keeps_records_without_an_export_and_writes_them_to_it(
    conn: Conn, key: SigningKey, tmp_path: Path
) -> None:
    run_id = seed_push(conn)
    Signer(db_url(conn), key).run_once()
    conn.execute("UPDATE repair_runs SET terminal = true, updated_at = now() - interval '100 days'")
    conn.commit()
    prune.delete_runs(conn, [run_id], 90, None)
    assert len(_envelopes(conn, run_id)) == 1
    file = tmp_path / "audit.jsonl"
    export = AuditExport(file)
    prune.delete_runs(conn, [run_id], 90, export)
    export.close()
    conn.commit()
    assert _envelopes(conn, run_id) == []
    lines = [json.loads(line) for line in file.read_text().split("\n") if line]
    (row,) = [e["row"] for e in lines if e["row"].get("kind") == records.SIGNED]
    assert _good(row["data"]["envelope"], key).good


def test_a_purged_run_leaves_no_record_and_gets_no_new_one(conn: Conn, key: SigningKey) -> None:
    run_id = seed_push(conn)
    service = Signer(db_url(conn), key)
    service.run_once()
    _end(conn, run_id)
    RepoRows(REPO).delete(conn, [run_id], lambda _table, _rows: None)
    conn.commit()
    assert service.run_once() == 0
    row = conn.execute("SELECT count(*) FROM audit_events WHERE run_id = %s", (run_id,)).fetchone()
    conn.commit()
    assert row == (0,)
    (outcome,) = signer.sign_now(db_url(conn), key, [run_id])
    assert "gone (pruned or purged)" in outcome.why


def test_a_record_changes_nothing_the_run_reads(conn: Conn, key: SigningKey) -> None:
    run_id = seed_push(conn)
    before = runs.last_transition(conn, run_id), runs.get(conn, run_id)
    conn.commit()
    Signer(db_url(conn), key).run_once()
    with connect(db_url(conn)) as other:
        assert (runs.last_transition(other, run_id), runs.get(other, run_id)) == before


ALICE = {"approved_by": "alice", "approved_by_id": 1, "approval": "comment 100"}
BOB = {"approved_by": "bob", "approved_by_id": 2, "approval": "comment 101"}


@pytest.mark.parametrize(
    ("again", "signed"),
    [([], True), ([ALICE], True), ([{**ALICE, "approved_by": "alice-renamed"}], True), ([BOB], False),
     ([ALICE, BOB], False), ([BOB, ALICE], False), ([{**ALICE, "approval": "comment 102"}], False)],
)  # fmt: skip
def test_a_retry_under_another_approval_has_no_record(
    conn: Conn, key: SigningKey, again: list[dict[str, Any]], signed: bool
) -> None:
    """Alice approved, the push was unclear, her comment went, Bob approved: a record must not name Alice."""
    run_id = seed_push(conn, approval={**ALICE, "rereads_kept": True})
    for row in again:
        runs.audit(conn, run_id, runs.APPROVAL_REREAD, row)
    conn.commit()
    assert Signer(db_url(conn), key).run_once() == int(signed)
    assert ["another approval" in r for r in _reasons(conn, run_id)] == ([] if signed else [True])


def test_an_approval_from_before_the_rereads_were_kept_has_no_record(conn: Conn, key: SigningKey) -> None:
    run_id = seed_push(conn, approval=ALICE)
    assert Signer(db_url(conn), key).run_once() == 0
    assert "before v0.8.0" in _reasons(conn, run_id)[0]


def test_the_step_keeps_an_approval_it_reads_again(conn: Conn, monkeypatch: pytest.MonkeyPatch) -> None:
    run_id = seed_push(conn)
    step = inspect.unwrap(github_steps.decision_step)
    found = Decision("approved", "bob", 2, "comment 101")
    monkeypatch.setattr(decision, "find_decision", lambda *a, **k: found)
    monkeypatch.setattr(github_steps, "annotate", lambda **k: None)
    rt = SimpleNamespace(
        database_url=db_url(conn), github=lambda r: None, approvers_for=lambda r: (), update_bots_for=lambda r: ()
    )
    monkeypatch.setattr(runtime, "current", lambda: rt)
    answer = step(REPO, 7, 1, "f" * 64, HEAD, True, None)
    assert step(REPO, 7, 1, "f" * 64, HEAD, True, None, run_id) == answer
    rows = conn.execute("SELECT data FROM audit_events WHERE kind = %s", (runs.APPROVAL_REREAD,)).fetchall()
    assert [r[0] for r in rows] == [BOB]  # the first call, with no run, kept nothing

    def refused(*args: Any) -> None:
        raise psycopg.errors.DataError("no")

    # The row cannot be written: the read does not count, and the retry writes nothing.
    monkeypatch.setattr(runs, "audit", refused)
    monkeypatch.setattr("time.sleep", lambda _s: None)
    with pytest.raises(UnclearResponseError, match="not recorded"):
        step(REPO, 7, 1, "f" * 64, HEAD, True, None, run_id)


def test_sign_for_a_repository_with_no_push_says_so(
    conn: Conn, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    keys.generate(tmp_path / "a.key")
    code, out = _admin(conn, "sign", "--repo", "acme/wdiget", key_file=tmp_path / "a.key")
    assert (code, out) == (1, "")
    assert "has no pushed run" in capsys.readouterr().err
