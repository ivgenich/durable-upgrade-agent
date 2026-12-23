"""A waiting run is held while a daily cap that applies to it has no room for a model call, and starts by itself when
the 24-hour window has room again (storage/cap_room.py, storage/admission.py, app/drainer.py)."""

import threading
from collections.abc import Callable

import psycopg
import pytest

from ddra.app.drainer import Drainer
from ddra.core.repo_settings import AccountEntry, RepoEntry, RepoPolicy
from ddra.core.states import State
from ddra.mac import alerts, report
from ddra.storage import admission, call_intents, runs, spend
from ddra.storage.cap_room import CapGate, Room
from ddra.storage.db import Conn, connect
from ddra.storage.spend_scope import Cap, committed
from ddra.workflows.runtime import spend_caps
from tests.app.test_service import StubEngine
from tests.helpers import db_url

pytestmark = pytest.mark.integration
NEED = 0.40
ACME, OTHER = 7, 9


def _gate(
    day: float | None = None, policy: RepoPolicy | None = None, need: float = NEED, start: float | None = None
) -> CapGate:
    return CapGate(lambda repo, account: spend_caps(day, policy, repo, account), need, need if start is None else start)


def _waiting(conn: Conn, pr: int, repo: str = "acme/widget") -> str:
    run = runs.create(conn, repo=repo, pr_number=pr, head_sha=f"h{pr}", base_sha="b", waiting=True)
    assert run is not None
    conn.commit()
    return run.run_id


def _paid(conn: Conn, repo: str, usd: float, *, account: int | None = ACME, hours_ago: float = 1, pr: int = 900) -> str:
    """An ended run of `repo` that paid `usd`."""
    run = runs.create(conn, repo=repo, pr_number=pr, head_sha="old", base_sha="b")
    assert run is not None
    if account is not None:
        runs.record_account(conn, run.run_id, account)
    runs.transition(conn, run.run_id, State.CANCELLED, reason="pr_not_open")
    conn.execute(
        "INSERT INTO usage_records (call_key, request_id, run_id, model, input_tokens, output_tokens, usd,"
        " pricing_version, created_at) VALUES (%s, %s, %s, 'm', 0, 0, %s, 'v', now() - make_interval(hours => %s))",
        (f"{run.run_id}:paid", f"req-{run.run_id}", run.run_id, usd, hours_ago),
    )
    conn.commit()
    return run.run_id


def _events(conn: Conn, run_id: str) -> list[tuple[str, str | None]]:
    rows = conn.execute(
        "SELECT kind, data->>'cap' FROM audit_events WHERE run_id = %s AND kind <> 'created' ORDER BY id", (run_id,)
    ).fetchall()
    conn.commit()
    return [(str(k), None if c is None else str(c)) for k, c in rows]


def _age_events(conn: Conn, run_id: str, minutes: float) -> None:
    conn.execute(
        "UPDATE audit_events SET created_at = created_at - make_interval(mins => %s) WHERE run_id = %s",
        (minutes, run_id),
    )
    conn.commit()


def _move_window(conn: Conn, hours: float) -> None:
    conn.execute("UPDATE usage_records SET created_at = created_at - make_interval(hours => %s)", (hours,))
    conn.commit()


def test_a_run_is_held_while_the_cap_is_full_and_released_as_the_window_moves(conn: Conn) -> None:
    _paid(conn, "acme/widget", 0.8)
    run = _waiting(conn, 1)
    gate = _gate(day=1.0)
    for _ in range(3):
        assert admission.admit(conn, 5, None, gate) == []
    assert admission.is_waiting(conn, run)
    assert _events(conn, run) == [("waiting_capped", "all runs")]  # one event, not one per pass
    _move_window(conn, 24)
    assert admission.admit(conn, 5, None, gate) == [run]
    assert _events(conn, run)[-1][0] == "admitted"


def test_room_for_exactly_one_call_is_room(conn: Conn) -> None:
    _paid(conn, "acme/widget", 0.6)
    run = _waiting(conn, 1)
    assert admission.admit(conn, 5, None, _gate(day=1.0)) == [run]


def test_a_repo_at_its_cap_does_not_block_the_runs_behind_it(conn: Conn) -> None:
    policy = RepoPolicy(repos={"acme/widget": RepoEntry(daily_budget_usd=0.5), "acme/docs": RepoEntry()})
    _paid(conn, "Acme/Widget", 0.3)  # the case of a name does not matter
    capped = [_waiting(conn, 1), _waiting(conn, 2)]
    behind = [_waiting(conn, 3, "acme/docs"), _waiting(conn, 4, "acme/docs")]
    gate = _gate(day=50.0, policy=policy)
    assert admission.admit(conn, 1, None, gate) == behind[:1]  # the held runs take no place, and the order is kept
    assert admission.admit(conn, 2, None, gate) == behind[1:]
    assert [r for r, _ in admission.waiting(conn)] == capped
    assert _events(conn, capped[0]) == [("waiting_capped", "repo acme/widget")]
    _move_window(conn, 24)
    assert admission.admit(conn, 3, None, gate) == capped[:1]  # room for one call at a time under $0.50


def test_an_account_at_its_cap_holds_its_repos_only(conn: Conn) -> None:
    """The waiting run has no account recorded: it comes from the window's runs, by repo, else by owner."""
    names = ("acme/widget", "acme/docs", "other/tool")
    policy = RepoPolicy(repos={n: RepoEntry() for n in names}, accounts={str(ACME): AccountEntry(daily_budget_usd=1.0)})
    _paid(conn, "acme/widget", 0.9)
    _paid(conn, "other/tool", 5.0, account=OTHER)
    same = _waiting(conn, 1, "acme/widget")
    sibling = _waiting(conn, 2, "acme/docs")
    other = _waiting(conn, 3, "other/tool")
    assert admission.admit(conn, 5, None, _gate(day=50.0, policy=policy)) == [other]
    for run in (same, sibling):
        assert _events(conn, run) == [("waiting_capped", f"account {ACME}")]


def test_runs_admitted_together_or_in_later_passes_do_not_count_the_same_room(conn: Conn) -> None:
    ids = [_waiting(conn, pr) for pr in range(1, 5)]
    gate = _gate(day=1.0)  # room for two calls of $0.40
    assert admission.admit(conn, 10, None, gate) == ids[:2]
    assert admission.admit(conn, 10, None, gate) == []  # still installing: they hold no reservation, but will
    for state in (State.PREFLIGHT, State.REPAIRING):
        runs.transition(conn, ids[0], state)
    conn.commit()
    assert spend.reserve(conn, call_key=f"{ids[0]}:1:1", run_id=ids[0], usd=0.35, caps=(Cap("all", 1.0),)).allowed
    assert admission.admit(conn, 10, None, gate) == []  # counted once: its reservation now, not both
    assert Room(conn, _gate(day=1.20)).full("acme/widget") is None  # two runs at work and a new one, 0.40 each
    call_intents.open_intent(conn, call_key=f"{ids[0]}:1:1", run_id=ids[0], usd=0.35)  # takes the reservation over
    conn.commit()
    assert Room(conn, _gate(day=1.20)).full("acme/widget") is None
    assert Room(conn, _gate(day=1.19)).full("acme/widget") == Cap("all", 1.19)
    runs.transition(conn, ids[0], State.VERIFYING)  # no more model calls: only what it holds counts
    runs.transition(conn, ids[1], State.CANCELLED, reason="pr_not_open")
    conn.commit()
    assert admission.admit(conn, 10, None, gate) == [ids[2]]


def test_two_passes_at_once_admit_no_more_than_the_room(conn: Conn) -> None:
    ids = [_waiting(conn, pr) for pr in range(1, 7)]
    url, gate = db_url(conn), _gate(day=1.0)
    start = threading.Barrier(2)
    got: list[list[str]] = []

    def one_pass() -> None:
        with connect(url) as own:
            start.wait()
            got.append(admission.admit(own, 10, None, gate))

    threads = [threading.Thread(target=one_pass) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert sorted(got) == [[], ids[:2]]


def test_with_no_cap_nothing_is_held_and_no_event_is_written(conn: Conn) -> None:
    _paid(conn, "acme/widget", 500.0)
    ids = [_waiting(conn, pr) for pr in range(1, 4)]
    assert admission.admit(conn, 2, None, None) == ids[:2]
    assert admission.admit(conn, 3, None, _gate(day=None)) == ids[2:]
    assert _events(conn, ids[2]) == [("admitted", None)]


def test_a_free_model_is_never_held(conn: Conn) -> None:
    _paid(conn, "acme/widget", 1.0)
    run = _waiting(conn, 1)
    assert admission.admit(conn, 5, None, _gate(day=1.0, need=0.0)) == [run]


@pytest.mark.parametrize("small", ["all", "repo"])
def test_a_cap_smaller_than_a_call_holds_nothing(conn: Conn, small: str) -> None:
    """Waiting would never end: the run starts and ends `daily_cap` (tests/integration/test_repair_round.py)."""
    policy = RepoPolicy(repos={"acme/widget": RepoEntry(daily_budget_usd=0.1 if small == "repo" else None)})
    _paid(conn, "acme/widget", 5.0)
    run = _waiting(conn, 1)
    assert admission.admit(conn, 5, None, _gate(day=0.3 if small == "all" else 50.0, policy=policy)) == [run]


def test_a_held_run_survives_a_restart_and_starts_once(conn: Conn) -> None:
    _paid(conn, "acme/widget", 0.8)
    run = _waiting(conn, 1)
    gate = _gate(day=1.0)
    before = StubEngine()
    Drainer(db_url(conn), before, max_active=5, cap_gate=gate).run_once()
    assert before.started == []
    after = StubEngine()
    restarted = Drainer(db_url(conn), after, max_active=5, cap_gate=gate)
    assert restarted.resume_active() == 0  # the start-up pass: neither the resume nor the admission starts it
    assert _events(conn, run) == [("waiting_capped", "all runs")]
    _move_window(conn, 24)
    restarted.run_once()
    restarted.run_once()
    assert after.started == [run]


def test_a_cap_raised_or_removed_at_a_restart_releases_the_run(conn: Conn) -> None:
    _paid(conn, "acme/widget", 0.8)
    run = _waiting(conn, 1)
    admission.admit(conn, 5, None, _gate(day=1.0))
    assert admission.admit(conn, 5, None, _gate(day=2.0)) == [run]


def test_an_unlisted_repo_wins_over_a_cap_and_each_change_is_recorded_once(conn: Conn) -> None:
    _paid(conn, "acme/widget", 0.8)
    run = _waiting(conn, 1)
    gate = _gate(day=1.0)

    def twice(allowed: Callable[[str], bool], limit: int) -> None:
        for _ in range(2):
            assert admission.admit(conn, limit, allowed, gate) == []

    twice(lambda _r: False, 5)
    twice(lambda _r: True, 5)
    _move_window(conn, 24)
    _age_events(conn, run, 11)
    twice(lambda _r: True, 0)  # room under the cap, no place under the limit
    assert _events(conn, run) == [
        ("waiting_unlisted", None),
        ("waiting_capped", "all runs"),
        ("waiting_uncapped", None),
    ]


def test_the_rooms_sums_are_the_caps_own(conn: Conn) -> None:
    """Paid, reserved, calling, open and orphaned amounts, against spend_scope.committed for each kind of cap."""
    paid = _paid(conn, "acme/widget", 0.11)
    docs = _paid(conn, "Acme/Docs", 0.23, pr=901)
    _paid(conn, "other/tool", 0.31, account=OTHER, pr=902)
    _paid(conn, "acme/old", 9.0, pr=903, hours_ago=25)
    _paid(conn, "acme/none", 0.05, account=None, pr=904)
    assert spend.reserve(conn, call_key=f"{paid}:1:2", run_id=paid, usd=0.07, caps=()).allowed
    for attempt in ("a", "b"):  # the second attempt orphans the one before
        call_intents.begin_attempt(conn, call_key=f"{docs}:1:2", run_id=docs, attempt=attempt, usd=0.013)
    call_intents.open_intent(conn, call_key=f"{docs}:1:3", run_id=docs, usd=0.017)
    conn.commit()
    used = Room(conn, _gate(day=1.0))._used
    caps = [Cap("all", 1.0), Cap("account", 1.0, str(ACME)), Cap("account", 1.0, str(OTHER))]
    caps += [Cap("repo", 1.0, r) for r in ("acme/widget", "acme/docs", "other/tool", "acme/none")]
    for cap in caps:
        assert used[(cap.kind, cap.key)] == pytest.approx(committed(conn, cap)), cap
    assert ("repo", "acme/old") not in used
    conn.commit()


def test_a_pass_makes_the_same_number_of_queries_for_many_waiting_runs(conn: Conn) -> None:
    _paid(conn, "acme/widget", 0.8)
    gate = _gate(day=1.0)

    def queries(runs_waiting: int) -> int:
        for pr in range(runs_waiting):
            _waiting(conn, pr + 1000 * runs_waiting)
        admission.admit(conn, 5, None, gate)  # writes the events
        seen: list[str] = []

        class Counting(psycopg.Cursor[tuple[object, ...]]):
            def execute(self, query, params=None, **kw):  # type: ignore[no-untyped-def, override]
                seen.append(str(query))
                return super().execute(query, params, **kw)

        with connect(db_url(conn)) as own:
            own.cursor_factory = Counting
            admission.admit(own, 5, None, gate)
        return len(seen)

    few = queries(1)
    assert few > 3
    assert queries(40) == few


def test_the_report_and_the_alert_name_the_cap_and_not_the_run_limit(conn: Conn) -> None:
    _paid(conn, "acme/widget", 0.8)
    old, young = _waiting(conn, 1), _waiting(conn, 2)
    admission.admit(conn, 5, None, _gate(day=1.0))
    conn.execute("UPDATE repair_runs SET created_at = now() - interval '30 hours' WHERE run_id = %s", (old,))
    conn.execute("UPDATE audit_events SET created_at = now() - interval '7 hours' WHERE run_id = %s", (old,))
    conn.commit()
    s = report.gather(conn, daily_cap_usd=100.0)
    assert (s.waiting, s.oldest_waiting, s.waiting_unlisted) == (0, None, 0)
    assert {h.run_id for h in s.held} == {old, young}
    assert f"held by a daily cap: 2 (all runs 2), the oldest for 7.0 h: {old}" in report.as_text(s)
    found = [a for a in alerts.check(s) if a.key.startswith(("held", "waiting"))]
    assert [a.key for a in found] == ["held:all"]
    assert "DDRA_BUDGET_USD_PER_DAY" in found[0].text
    assert "DDRA_MAX_ACTIVE_RUNS" not in found[0].text
    assert [a for a in alerts.check(s, waiting_after_s=8 * 3600) if a.key.startswith("held")] == []


def test_a_change_of_cap_keeps_the_time_and_a_release_starts_the_wait_again(conn: Conn) -> None:
    policy = RepoPolicy(repos={"acme/widget": RepoEntry(daily_budget_usd=0.5)})
    _paid(conn, "acme/widget", 0.8)
    run = _waiting(conn, 1)
    admission.admit(conn, 5, None, _gate(day=1.0, policy=policy))
    conn.execute("UPDATE repair_runs SET created_at = now() - interval '9 hours' WHERE run_id = %s", (run,))
    conn.execute("UPDATE audit_events SET created_at = now() - interval '7 hours' WHERE run_id = %s", (run,))
    conn.commit()
    admission.admit(conn, 5, None, _gate(day=50.0, policy=policy))  # the repo's cap holds it now
    held = report.gather(conn).held
    assert [(h.kind, h.cap) for h in held] == [("repo", "repo acme/widget")]
    assert held[0].held_s == pytest.approx(7 * 3600, abs=60)
    admission.admit(conn, 0, None, _gate(day=50.0))  # room, but no place: not recorded yet (SETTLE_S)
    assert len(report.gather(conn).held) == 1
    _age_events(conn, run, 11)
    admission.admit(conn, 0, None, _gate(day=50.0))
    s = report.gather(conn)
    assert s.held == []
    assert s.oldest_waiting is not None
    assert s.oldest_waiting.waited_s < 60  # not 9 h: the active-run limit has kept it only since now


def test_a_released_run_has_room_for_all_its_calls(conn: Conn) -> None:
    """Room for one call is not enough: the run would pay for some calls and then meet the cap with nothing done."""
    gate, caps = _gate(day=2.0, start=2 * NEED), (Cap("all", 2.0),)
    _paid(conn, "acme/widget", 1.25)
    first, second = _waiting(conn, 1), _waiting(conn, 2)
    assert admission.admit(conn, 5, None, gate) == []  # room for one call, not for a run
    conn.execute("UPDATE usage_records SET usd = 1.15")
    conn.commit()
    assert admission.admit(conn, 5, None, gate) == [first]
    for turn in range(8):  # $0.40 spent in all, one reservation at a time
        key = f"{first}:1:{turn}"
        assert spend.reserve(conn, call_key=key, run_id=first, usd=NEED, caps=caps).allowed
        conn.execute("DELETE FROM spend_reservations WHERE call_key = %s", (key,))
        conn.execute(
            "INSERT INTO usage_records (call_key, request_id, run_id, model, input_tokens, output_tokens, usd,"
            " pricing_version) VALUES (%s, %s, %s, 'm', 0, 0, 0.05, 'v')",
            (key, f"req-{key}", first),
        )
        conn.commit()
        assert admission.admit(conn, 5, None, gate) == []  # and the next run does not take the room meanwhile
    assert admission.is_waiting(conn, second)


def test_a_cap_between_one_call_and_a_run_starts_one_run_when_unused(conn: Conn) -> None:
    gate = _gate(day=0.6, start=2 * NEED)
    first, second = _waiting(conn, 1), _waiting(conn, 2)
    assert admission.admit(conn, 5, None, gate) == [first]
    assert admission.is_waiting(conn, second)


def test_the_open_calls_of_an_ended_run_hold_no_room(conn: Conn) -> None:
    """A run ended `model_refused` leaves its intent open: nothing was paid and no call is coming."""
    ended = _paid(conn, "acme/widget", 0.0)
    call_intents.open_intent(conn, call_key=f"{ended}:1:1", run_id=ended, usd=0.5)
    assert spend.reserve(conn, call_key=f"{ended}:1:2", run_id=ended, usd=0.4, caps=()).allowed
    conn.commit()
    run = _waiting(conn, 1)
    assert committed(conn, Cap("all", 1.0)) == 0.0
    assert admission.admit(conn, 5, None, _gate(day=1.0)) == [run]


def test_a_cap_too_small_for_a_call_does_not_open_the_other_caps(conn: Conn) -> None:
    policy = RepoPolicy(repos={"acme/widget": RepoEntry(daily_budget_usd=0.1)})
    _paid(conn, "acme/docs", 0.9)
    run = _waiting(conn, 1)
    assert admission.admit(conn, 5, None, _gate(day=1.0, policy=policy)) == []
    assert _events(conn, run) == [("waiting_capped", "all runs")]


def test_a_hold_that_comes_and_goes_writes_little_and_keeps_its_time(conn: Conn) -> None:
    _paid(conn, "acme/widget", 0.8)
    run = _waiting(conn, 1)
    full, free = _gate(day=1.0), _gate(day=50.0)
    for gate in (full, free) * 10:
        admission.admit(conn, 0, None, gate)
    assert _events(conn, run) == [("waiting_capped", "all runs")]
    conn.execute("UPDATE repair_runs SET created_at = now() - interval '9 hours' WHERE run_id = %s", (run,))
    _age_events(conn, run, 7 * 60)
    admission.admit(conn, 0, None, free)
    _age_events(conn, run, 11)
    admission.admit(conn, 0, None, full)  # held again after 11 minutes: the same wait
    assert [k for k, _ in _events(conn, run)] == ["waiting_capped", "waiting_uncapped", "waiting_capped"]
    assert report.gather(conn).held[0].held_s > 7 * 3600
