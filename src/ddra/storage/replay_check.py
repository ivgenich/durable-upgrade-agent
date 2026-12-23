"""The caps read again by every attempt of a paid model call, a replay or a recovery included.

The reservation step is recorded, so a workflow recovered after a crash replays its "allowed" and never asks again.
Without this check, a process killed after each call and before its usage row would pay for the same call on every
recovery: each earlier attempt was counted (as an orphaned call), but nothing stopped the next one.

`begin_checked` runs inside the model step, right before the call, in one transaction under the caps' lock:
1. mark this attempt `calling` (an earlier attempt still `calling` is counted as orphaned, call_intents.py);
2. read the run's spend and every daily cap's scope, now counting this call at its worst case;
3. if any is over its cap, mark the intent `refused`: it holds no room, the orphaned calls stay counted, and the
   step returns the reason instead of calling.
On a step's normal attempt this passes whenever the reservation passed: the same amounts are counted.
"""

from dataclasses import dataclass
from decimal import Decimal

from ddra.storage import call_intents
from ddra.storage.db import Conn
from ddra.storage.spend import take_lock
from ddra.storage.spend_scope import EPS_USD, Cap, over


@dataclass(frozen=True)
class Refused:
    why: str
    daily: bool  # a daily cap refused, not the run's own


def run_spent(conn: Conn, run_id: str) -> float:
    """The run's usage rows plus what its intents charge (orphaned calls, a call in flight)."""
    row = conn.execute("SELECT coalesce(sum(usd), 0) FROM usage_records WHERE run_id = %s", (run_id,)).fetchone()
    value = row[0] if row else 0
    paid = float(value) if isinstance(value, (Decimal, int, float)) else 0.0
    return paid + call_intents.charged_for_run(conn, run_id)


def begin_checked(
    conn: Conn,
    *,
    call_key: str,
    run_id: str,
    attempt: str,
    usd: float,
    run_cap: float | None,
    caps: tuple[Cap, ...],
) -> Refused | None:
    """Begin the attempt if every cap still has room for it. None: call. Else why not (the intent is then `refused`).
    Commits its own transaction, so the orphan count stays even when the call is refused."""
    refused: Refused | None = None
    with conn.transaction():
        take_lock(conn)
        call_intents.begin_attempt(conn, call_key=call_key, run_id=run_id, attempt=attempt, usd=usd)
        if run_cap is not None and (spent := run_spent(conn, run_id)) > run_cap + EPS_USD:
            refused = Refused(
                f"the run's ${run_cap:.2f} cap: ${spent:.4f} counted with this call (replay check)", False
            )
        elif (cap := over(conn, caps, adding=0.0, other_than=call_key)[0]) is not None:
            refused = Refused(f"the ${cap.usd:.2f} spend cap of {cap.label} in 24 hours (replay check)", True)
        if refused is not None:
            conn.execute(
                "UPDATE call_intents SET state = 'refused', updated_at = now() WHERE call_key = %s AND attempt = %s",
                (call_key, attempt),
            )
    conn.commit()
    return refused
