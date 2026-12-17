"""The spend caps across runs: reservations for calls in flight, checked and taken under one lock.

Parallel runs each reserve their next call's worst case here before calling the model. The check (for every cap:
what its scope paid in the last 24 h + open reservations + this call <= the cap) and the insert happen in one
transaction under a Postgres advisory lock, so two runs can never both take the last room. The caps are the
service's daily cap over all runs, and the optional caps of the run's installation and repo (storage/spend_scope.py,
core/repo_settings.py). Just before the call, the call's intent takes the room over (storage/call_intents.py; it
deletes the reservation), and "paid" includes what intents hold: calls in flight and calls killed before their
usage row, at their worst case. A reservation left by a crashed or failed call stops counting after
RESERVATION_TTL_S. The model step checks the caps again on every attempt (storage/replay_check.py).
"""

from dataclasses import dataclass

from ddra.storage.db import Conn
from ddra.storage.spend_scope import DAY_S, RESERVATION_TTL_S, Cap, over

__all__ = ["DAY_S", "LOCK", "RESERVATION_TTL_S", "Reserved", "reserve", "settle", "take_lock"]
LOCK = "ddra:daily-spend"


@dataclass(frozen=True)
class Reserved:
    allowed: bool
    seen: float  # what the refusing cap's scope (or, if allowed, the scope with least room) had committed
    cap: Cap | None  # the cap that refused; None when allowed


def take_lock(conn: Conn) -> None:
    """The caps' transaction lock: inside a transaction, held until it ends."""
    conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (LOCK,))


def reserve(conn: Conn, *, call_key: str, run_id: str, usd: float, caps: tuple[Cap, ...]) -> Reserved:
    """Check every cap and, if all have room, hold `usd` for the call. Commits its own transaction."""
    with conn.transaction():
        take_lock(conn)
        refused, seen = over(conn, caps, adding=usd, other_than=call_key)
        if refused is not None:
            return Reserved(False, seen, refused)
        conn.execute(
            "INSERT INTO spend_reservations (call_key, run_id, usd) VALUES (%s, %s, %s)"
            " ON CONFLICT (call_key) DO UPDATE SET usd = EXCLUDED.usd, created_at = now()",
            (call_key, run_id, usd),
        )
    conn.commit()
    return Reserved(True, seen, None)


def settle(conn: Conn, call_key: str) -> None:
    """The call's usage row is written: its reservation no longer holds room."""
    with conn.transaction():
        conn.execute("DELETE FROM spend_reservations WHERE call_key = %s", (call_key,))
