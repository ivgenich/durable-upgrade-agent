"""Call intents: what a paid model call may cost, held on the books from before the call until its usage row.

Without them, a process killed after the model call was paid and before its usage row was written left that call
on nobody's books: the replay called the model again and only the second call was counted, by the run's cap and
by the daily cap. Now:

1. `open_intent`, in its own recorded step before the call (round_steps.intent_step), writes the call's reserved
   worst case. It takes over the call's spend_reservations row, so the room is held once.
2. `begin_attempt`, inside the model step just before the call, marks the intent `calling` under a fresh attempt
   token. If it finds the intent already `calling` under another token, an earlier attempt called the model and
   was never settled (a kill or a hard exit): that call is moved to `orphaned_usd` at its reserved worst case,
   where it stays counted.
3. `settle`, in the same transaction as the usage row, marks it `settled`: the usage row counts instead.
   `release` (the call raised: taken as unpaid, as model_retry.py does) puts it back to `open`.
4. `refused` (storage/replay_check.py): the caps, read again by this attempt, had no room, so nothing was called.
   It holds no room; its orphaned calls stay counted.

`charged_for_run` and `held_since` are what the two caps add to the usage rows. Over-counting is possible and
accepted: a kill after `begin_attempt` committed and before the request left counts one call that was never sent,
at its worst case. Under-counting a paid call is what this closes.
"""

from decimal import Decimal

from ddra.storage.db import Conn

OPEN_TTL_S = 3600.0  # an `open` intent (no call in flight) holds room this long, like a reservation


def _float(row: tuple[object, ...] | None) -> float:
    value = row[0] if row else 0
    return float(value) if isinstance(value, (Decimal, int, float)) else 0.0


def open_intent(conn: Conn, *, call_key: str, run_id: str, usd: float) -> None:
    """Safe to repeat: an intent that exists is left as it is."""
    with conn.transaction():
        conn.execute(
            "INSERT INTO call_intents (call_key, run_id, usd) VALUES (%s, %s, %s) ON CONFLICT (call_key) DO NOTHING",
            (call_key, run_id, usd),
        )
        conn.execute("DELETE FROM spend_reservations WHERE call_key = %s", (call_key,))


def begin_attempt(conn: Conn, *, call_key: str, run_id: str, attempt: str, usd: float) -> None:
    """Mark the intent `calling` under `attempt`, counting an earlier unsettled attempt as orphaned. Safe to repeat
    with the same token. With no intent (a step called without intent_step), one is written at `usd`."""
    with conn.transaction():
        conn.execute(
            "INSERT INTO call_intents AS i (call_key, run_id, usd, state, attempt) VALUES (%s, %s, %s, 'calling', %s)"
            " ON CONFLICT (call_key) DO UPDATE SET"
            "  orphaned_calls = i.orphaned_calls"
            "    + CASE WHEN i.state = 'calling' AND i.attempt <> EXCLUDED.attempt THEN 1 ELSE 0 END,"
            "  orphaned_usd = i.orphaned_usd"
            "    + CASE WHEN i.state = 'calling' AND i.attempt <> EXCLUDED.attempt THEN i.usd ELSE 0 END,"
            "  state = 'calling', attempt = EXCLUDED.attempt, updated_at = now()",
            (call_key, run_id, usd, attempt),
        )


def settle(conn: Conn, *, call_key: str, attempt: str) -> None:
    """The attempt's usage row is written (call this in the same transaction or block)."""
    conn.execute(
        "UPDATE call_intents SET state = 'settled', updated_at = now() WHERE call_key = %s AND attempt = %s",
        (call_key, attempt),
    )


def release(conn: Conn, *, call_key: str, attempt: str) -> None:
    """The attempt's call raised (unpaid): the intent holds room again as `open`, for the retry."""
    with conn.transaction():
        conn.execute(
            "UPDATE call_intents SET state = 'open', updated_at = now()"
            " WHERE call_key = %s AND attempt = %s AND state = 'calling'",
            (call_key, attempt),
        )


def charged_for_run(conn: Conn, run_id: str) -> float:
    """What the run's own cap adds to its usage rows: orphaned calls, and a call in flight, at their worst case."""
    return _float(
        conn.execute(
            "SELECT coalesce(sum(orphaned_usd + CASE WHEN state = 'calling' THEN usd ELSE 0 END), 0)"
            " FROM call_intents WHERE run_id = %s",
            (run_id,),
        ).fetchone()
    )


def held_since(conn: Conn, seconds: float) -> float:
    """What the daily cap adds to the usage rows of the last `seconds`: orphaned calls and calls in flight at
    their worst case, and `open` intents of the last OPEN_TTL_S."""
    return _float(
        conn.execute(
            "SELECT coalesce(sum(orphaned_usd"
            "  + CASE WHEN state = 'calling' THEN usd"
            "         WHEN state = 'open' AND updated_at > now() - make_interval(secs => %s) THEN usd"
            "         ELSE 0 END), 0)"
            " FROM call_intents WHERE updated_at > now() - make_interval(secs => %s)",
            (OPEN_TTL_S, seconds),
        ).fetchone()
    )


def orphaned_calls(conn: Conn, run_id: str) -> int:
    row = conn.execute("SELECT coalesce(sum(orphaned_calls), 0) FROM call_intents WHERE run_id = %s", (run_id,))
    return int(_float(row.fetchone()))
