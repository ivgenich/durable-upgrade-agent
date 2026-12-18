"""A crash loop with real kills: the round is SIGKILLed after its paid model call and before the usage row, again
and again, and DBOS recovers it each time. The model step reads the caps again on every attempt
(storage/replay_check.py), so the calls stop at the cap and the round ends over budget.

Needs Postgres (DDRA_TEST_DATABASE_URL) and Docker. The model is scripted and priced as a real one, so it costs $0.
"""

import json
import signal
import subprocess
from pathlib import Path

import pytest

from ddra.agent.pricing import PriceTable
from ddra.storage import call_intents
from ddra.storage.db import Conn
from ddra.storage.replay_check import run_spent
from ddra.workflows.reserve_steps import input_bound
from tests.faults.priced_script import MODEL, PricedScript
from tests.faults.test_round_kill import _seed_run, _spec, _volumes, _worker
from tests.helpers import PRICE_FILE, require_docker

pytestmark = pytest.mark.integration
KILL_AT = "round.before_usage_recorded"
MAX_WORKERS = 8


def _worst() -> float:
    """One call's reserved worst case, as reserve_call_step prices the priced script's calls."""
    script = PricedScript([], Path("unused"))
    counted = script.count_input_tokens(system="", tools=[], messages=[])
    prices = PriceTable.load(PRICE_FILE)
    return prices.worst_case_usd(MODEL, input_tokens=input_bound(counted), max_output_tokens=script.max_tokens)


@pytest.mark.parametrize(
    ("cap", "run_cap_calls", "day_cap_calls", "paid"),
    [("run", 3.5, None, 3), ("day", None, 2.5, 2)],
    ids=["run_cap", "day_cap"],  # no "None" in the id: tests/faults/summary.py reads that as a no-kill control
)
def test_a_crash_loop_stops_paying_at_the_cap(
    conn: Conn, tmp_path: Path, cap: str, run_cap_calls: float | None, day_cap_calls: float | None, paid: int
) -> None:
    require_docker()
    worst = _worst()
    run_id = f"loop-{cap}"
    _seed_run(conn, run_id)
    spec = _spec(tmp_path, run_id)
    spec["max_usd"] = worst * (run_cap_calls or 100.0)
    calls = tmp_path / "calls.log"
    env = {"DDRA_PRICED_CALL_LOG": str(calls)}
    if day_cap_calls is not None:
        env["DDRA_TEST_DAY_CAP"] = repr(worst * day_cap_calls)
    kills = 0
    try:
        for _ in range(MAX_WORKERS):
            done = _worker(conn, spec, KILL_AT, env)  # every start is set to die at the same point
            if done.returncode != -signal.SIGKILL:
                break
            kills += 1
    finally:
        subprocess.run(["docker", "volume", "rm", "-f", *_volumes(run_id)], capture_output=True)
    assert done.returncode == 0, done.stderr[-3000:]
    result = json.loads(done.stdout.strip().splitlines()[-1])
    assert result["outcome"] == "budget"  # the round ended: no fresh call after the cap
    assert "replay check" in result["final_text"]
    assert kills == paid  # each start paid once and was killed, until the check refused
    assert calls.read_text().split() == ["1"] * paid  # the API received turn 1 this many times, no more
    assert call_intents.orphaned_calls(conn, run_id) == paid
    books = run_spent(conn, run_id)
    conn.commit()
    assert books == pytest.approx(worst * paid, rel=1e-4)  # every killed call stays counted at its worst case
