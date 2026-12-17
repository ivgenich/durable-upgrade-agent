"""A crash loop cannot keep paying for the same call: the model step reads the caps again on every attempt
(storage/replay_check.py).

The simulation runs the model step's body against Postgres the way DBOS recovery does: the reservation and the
intent are recorded once, then the step runs again after each "kill". The kill is an exception at the failpoint
between the paid call and its usage row, which leaves the books as a SIGKILL there does (the intent stays
`calling`). tests/faults/test_crash_loop.py does the same with real SIGKILLs and DBOS recovery.
"""

from pathlib import Path
from typing import Any

import pytest

from ddra.agent.mock_provider import final_turn
from ddra.core.repo_settings import InstallationEntry, RepoEntry, RepoPolicy
from ddra.pricing import load_prices
from ddra.storage import call_intents, runs
from ddra.storage.db import Conn
from ddra.storage.replay_check import run_spent
from ddra.storage.spend_scope import Cap, committed
from ddra.workflows import round_steps, runtime
from tests.faults.priced_script import PricedScript
from tests.helpers import db_url

pytestmark = pytest.mark.integration
WORST = 0.10  # the call's reserved worst case, held by its intent
KILL_AT = "round.before_usage_recorded"
MESSAGES = [{"role": "user", "content": "fix it"}]
INSTALLATION = 4242


class KilledError(Exception):
    pass


def _kill_at_failpoint(monkeypatch: pytest.MonkeyPatch) -> None:
    def failpoint(name: str) -> None:
        if name == KILL_AT:
            raise KilledError(name)

    monkeypatch.setattr(round_steps, "failpoint", failpoint)


def _setup(conn: Conn, tmp_path: Path, **rt: Any) -> tuple[str, Path]:
    run = runs.create(conn, repo="acme/widget", pr_number=1, head_sha="h", base_sha="b")
    assert run is not None
    runs.record_installation(conn, run.run_id, INSTALLATION)
    conn.commit()
    calls = tmp_path / "calls.log"
    provider = PricedScript([final_turn("done")] * 20, calls)
    runtime.configure(runtime.Runtime(provider, load_prices(), db_url(conn), work_dir=tmp_path, **rt))
    return run.run_id, calls


def _step() -> Any:
    fn = round_steps.model_turn_step
    while hasattr(fn, "__wrapped__"):
        fn = fn.__wrapped__
    return fn


def _crash_loop(run_id: str, *, run_cap: float, recoveries: int) -> list[str]:
    """The intent is written once (its step was recorded), then the model step runs and is killed, again and again.
    Returns what each attempt ended with."""
    key = f"{run_id}:1:1"
    step = _step()
    round_steps.intent_step.__wrapped__.__wrapped__(run_id, key, WORST)  # type: ignore[attr-defined]
    ends: list[str] = []
    for _ in range(recoveries):
        try:
            out = step(
                run_id,
                1,
                1,
                MESSAGES,
                WORST,
                "npm",
                run_cap_usd=run_cap,
                repo="acme/widget",
                installation_id=INSTALLATION,
            )
        except KilledError:
            ends.append("killed")
            continue
        ends.append("refused" if "refused" in out else "booked")
    return ends


def _calls(log: Path) -> int:
    return len(log.read_text().split()) if log.exists() else 0


def test_a_crash_loop_stops_at_the_runs_cap(conn: Conn, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    run_id, log = _setup(conn, tmp_path)
    _kill_at_failpoint(monkeypatch)
    ends = _crash_loop(run_id, run_cap=0.35, recoveries=8)
    # 1 call, then a kill, each time: 0.10, 0.20, 0.30 counted with the call in flight; the 4th would make 0.40.
    assert ends == ["killed"] * 3 + ["refused"] * 5
    assert _calls(log) == 3  # what the API received, counted outside our books
    assert call_intents.orphaned_calls(conn, run_id) == 3
    assert run_spent(conn, run_id) == pytest.approx(0.30)  # the books hold every call at its worst case ...
    assert run_spent(conn, run_id) <= 0.35  # ... and never pass the cap
    state = conn.execute("SELECT state FROM call_intents WHERE run_id = %s", (run_id,)).fetchone()
    assert state == ("refused",)  # holds no room beyond its orphaned calls


def test_a_crash_loop_stops_at_the_installations_daily_cap(
    conn: Conn, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    policy = RepoPolicy(
        repos={"acme/widget": RepoEntry()}, installations={str(INSTALLATION): InstallationEntry(daily_budget_usd=0.25)}
    )
    run_id, log = _setup(conn, tmp_path, repo_policy=policy, budget_usd_per_day=10.0)
    _kill_at_failpoint(monkeypatch)
    ends = _crash_loop(run_id, run_cap=100.0, recoveries=6)
    assert ends == ["killed"] * 2 + ["refused"] * 4
    assert _calls(log) == 2
    assert committed(conn, Cap("installation", 0.25, str(INSTALLATION))) == pytest.approx(0.20)
    conn.commit()


def test_without_kills_the_check_lets_the_call_through_once(
    conn: Conn, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """On a step's normal attempt the check passes whenever the reservation passed: the run's cap leaves room for
    exactly this call's worst case."""
    run_id, log = _setup(conn, tmp_path, budget_usd_per_day=WORST)
    ends = _crash_loop(run_id, run_cap=WORST, recoveries=1)
    assert ends == ["booked"]
    assert _calls(log) == 1
    assert call_intents.orphaned_calls(conn, run_id) == 0
    assert committed(conn, Cap("all", WORST)) < WORST  # the usage row (the real price) replaced the worst case
