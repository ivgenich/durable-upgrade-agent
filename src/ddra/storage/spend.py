"""The spend cap across runs: reservations for calls in flight, checked and taken under one lock.

Parallel runs each reserve their next call's worst case here before calling the model. The check (paid in the last
24 h + open reservations + this call <= cap) and the insert happen in one transaction under a Postgres advisory
lock, so two runs can never both take the last room. Just before the call, the call's intent takes the room over
(storage/call_intents.py; it deletes the reservation), and "paid" includes what intents hold: calls in flight and
calls killed before their usage row, at their worst case. A reservation left by a crashed or failed call stops
counting after RESERVATION_TTL_S.
"""

from decimal import Decimal

from ddra.storage import call_intents
from ddra.storage.db import Conn

DAY_S = 24 * 3600.0
RESERVATION_TTL_S = 3600.0  # longer than a call (300 s timeout) and its durable outage retries (27.5 min)
_LOCK = "ddra:daily-spend"


def _float(row: tuple[object, ...] | None) -> float:
    value = row[0] if row else 0
    return float(value) if isinstance(value, (Decimal, int, float)) else 0.0


def reserve(conn: Conn, *, call_key: str, run_id: str, usd: float, cap: float) -> tuple[bool, float]:
    """(allowed, committed spend seen: paid in 24 h + other open reservations). Commits its own transaction."""
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (_LOCK,))
        paid = _float(
            conn.execute(
                "SELECT coalesce(sum(usd), 0) FROM usage_records WHERE created_at > now() - make_interval(secs => %s)",
                (DAY_S,),
            ).fetchone()
        )
        paid += call_intents.held_since(conn, DAY_S)
        held = _float(
            conn.execute(
                "SELECT coalesce(sum(usd), 0) FROM spend_reservations"
                " WHERE call_key <> %s AND created_at > now() - make_interval(secs => %s)",
                (call_key, RESERVATION_TTL_S),
            ).fetchone()
        )
        seen = paid + held
        if seen + usd > cap:
            return False, seen
        conn.execute(
            "INSERT INTO spend_reservations (call_key, run_id, usd) VALUES (%s, %s, %s)"
            " ON CONFLICT (call_key) DO UPDATE SET usd = EXCLUDED.usd, created_at = now()",
            (call_key, run_id, usd),
        )
    conn.commit()
    return True, seen


def settle(conn: Conn, call_key: str) -> None:
    """The call's usage row is written: its reservation no longer holds room."""
    with conn.transaction():
        conn.execute("DELETE FROM spend_reservations WHERE call_key = %s", (call_key,))
