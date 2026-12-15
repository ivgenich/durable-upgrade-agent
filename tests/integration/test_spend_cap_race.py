"""M6 (docs/reviews/review-security.md): the spend cap across runs holds when many runs reserve at once (the race
a later agent check reproduced; that report is not kept)."""

import threading
from pathlib import Path
from typing import Any

import pytest

from ddra.pricing import load_prices
from ddra.storage import runs, spend
from ddra.storage.db import Conn
from ddra.workflows import reserve_steps, runtime
from tests.helpers import db_url

pytestmark = pytest.mark.integration


class Priced:
    model = "claude-sonnet-5-5"
    max_tokens = 16_000

    def count_input_tokens(self, **_: Any) -> int:
        return 1_000

    def complete(self, **_: Any) -> Any:
        raise AssertionError


def _setup(conn: Conn, tmp_path: Path) -> str:
    run = runs.create(conn, repo="o/r", pr_number=1, head_sha="h", base_sha="b")
    assert run is not None
    conn.execute(
        "INSERT INTO usage_records (call_key, request_id, run_id, model, input_tokens, output_tokens, usd,"
        " pricing_version) VALUES ('k', 'q', %s, 'claude-sonnet-5-5', 0, 0, 4.80, 'v')",
        (run.run_id,),
    )
    conn.commit()
    rt = runtime.Runtime(Priced(), load_prices(), db_url(conn), work_dir=tmp_path, budget_usd_per_day=5.0)
    runtime.configure(rt)
    return run.run_id


def test_parallel_reservations_never_pass_the_cap(conn: Conn, tmp_path: Path) -> None:
    run_id = _setup(conn, tmp_path)
    step = reserve_steps.reserve_call_step.__wrapped__.__wrapped__  # type: ignore[attr-defined]
    out: list[dict[str, Any]] = []
    msgs = [{"role": "user", "content": "x"}]
    threads = [
        threading.Thread(target=lambda n=n: out.append(step(msgs, run_id, f"{run_id}:1:{n}", 100.0))) for n in range(10)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    allowed = [o for o in out if o["allowed"]]
    assert len(out) == 10
    worst = out[0]["usd"]
    assert 4.80 + worst <= 5.0 < 4.80 + 2 * worst  # exactly one call fits
    assert len(allowed) == 1
    held = conn.execute("SELECT count(*), sum(usd) FROM spend_reservations").fetchone()
    assert held is not None
    assert held[0] == 1


def test_a_settled_call_frees_its_reservation(conn: Conn, tmp_path: Path) -> None:
    run_id = _setup(conn, tmp_path)
    step = reserve_steps.reserve_call_step.__wrapped__.__wrapped__  # type: ignore[attr-defined]
    msgs = [{"role": "user", "content": "x"}]
    assert step(msgs, run_id, f"{run_id}:1:1", 100.0)["allowed"]
    assert not step(msgs, run_id, f"{run_id}:1:2", 100.0)["allowed"]  # the first one holds the room
    spend.settle(conn, f"{run_id}:1:1")
    conn.commit()
    assert step(msgs, run_id, f"{run_id}:1:2", 100.0)["allowed"]  # (no usage row was written for it: test only)
