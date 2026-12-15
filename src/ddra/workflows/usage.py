"""usage_records: one row per PAID model call, and the run's total spend read back from them.

The key is (call_key, request_id). call_key names the turn ({run_id}:{round}:{turn}); request_id names the API
call. A step that crashes after its row commits but before DBOS records the step runs again on recovery and pays
again: that second call has its own request id, so it gets its own row and the run's total stays true. Writing
the same call twice (a retried transaction) is still a no-op.

A step killed after the call was paid but before its row committed leaves that call with no row. The replay pays
again; the first call stays on the books through its call intent (storage/call_intents.py), at its worst case, and
`run_spent_usd` and `spent_since` add it.
"""

from decimal import Decimal

from ddra.agent.provider import Turn
from ddra.storage import call_intents
from ddra.storage.db import Conn


def record_usage(
    conn: Conn, *, call_key: str, request_id: str, run_id: str, turn: Turn, usd: float, pricing_version: str
) -> None:
    u = turn.usage
    with conn.transaction():
        conn.execute(
            "INSERT INTO usage_records (call_key, request_id, run_id, model, input_tokens, output_tokens, cache_read,"
            " cache_write, usd, pricing_version) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
            " ON CONFLICT (call_key, request_id) DO NOTHING",
            (
                call_key,
                request_id,
                run_id,
                turn.model,
                u.input_tokens,
                u.output_tokens,
                u.cache_read_tokens,
                u.cache_write_tokens,
                usd,
                pricing_version,
            ),
        )


def run_spent_usd(conn: Conn, run_id: str) -> float:
    """Everything paid for this run so far, across rounds, retries and crashes: its usage rows, plus calls killed
    before their row was written (and a call in flight) at their worst case."""
    row = conn.execute("SELECT coalesce(sum(usd), 0) FROM usage_records WHERE run_id = %s", (run_id,)).fetchone()
    total = row[0] if row else 0
    paid = float(total) if isinstance(total, (Decimal, int, float)) else 0.0
    return paid + call_intents.charged_for_run(conn, run_id)


def spent_since(conn: Conn, seconds: float) -> float:
    """What all runs together paid in the last `seconds` (the optional daily cap)."""
    row = conn.execute(
        "SELECT coalesce(sum(usd), 0) FROM usage_records WHERE created_at > now() - make_interval(secs => %s)",
        (seconds,),
    ).fetchone()
    total = row[0] if row else 0
    paid = float(total) if isinstance(total, (Decimal, int, float)) else 0.0
    return paid + call_intents.held_since(conn, seconds)
