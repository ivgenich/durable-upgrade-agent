"""Spend caps over the last 24 hours, each over its own scope: all runs, one account's runs, one repo's runs.

A run belongs to the scope of its repo (repair_runs.repo) and of the account recorded for it when its repair began
(repair_runs.account_id): the GitHub user or organization whose App installation held the repo. A repo renamed or
moved later never moves spend already made. The account id, not the installation id, keys the cap: an uninstall and
reinstall of the App gives a new installation id under the same account, and must not start a fresh cap.

What a scope has committed is what the daily cap has always counted, limited to the scope's runs: usage rows of the
last 24 hours, what call intents hold (calls in flight, calls killed before their usage row, open intents), and open
reservations. One account's spend never counts against another account's cap.
"""

from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from ddra.storage.call_intents import OPEN_TTL_S
from ddra.storage.db import Conn

DAY_S = 24 * 3600.0
RESERVATION_TTL_S = 3600.0  # longer than a call (300 s timeout) and its durable outage retries (27.5 min)
DAILY_CAP = "daily_cap"  # the reason a run ends with when one of these caps refused its next model call
EPS_USD = 1e-6  # amounts are stored as numeric(12, 6): a sum may differ from the float check by this much

Kind = Literal["all", "account", "repo"]


@dataclass(frozen=True)
class Cap:
    kind: Kind
    usd: float
    key: str = ""  # the account id, or owner/name in lower case (repo); "" for all runs

    @property
    def label(self) -> str:
        return {"all": "all runs", "account": f"account {self.key}", "repo": f"repo {self.key}"}[self.kind]


# Each query starts from the rows of the window (an index on the time column) and keeps the cap's scope through the
# run's row (its primary key): every run, one repo's runs (case folded), or the runs of one account (by id).
_PAID = (
    "SELECT coalesce(sum(u.usd), 0) FROM usage_records u JOIN repair_runs r ON r.run_id = u.run_id"
    " WHERE u.created_at > now() - make_interval(secs => %(day)s)"
    " AND (%(kind)s = 'all'"
    "  OR (%(kind)s = 'repo' AND lower(r.repo) = %(key)s)"
    "  OR (%(kind)s = 'account' AND r.account_id::text = %(key)s))"
)
# What one intent (alias i) of a run (alias r) holds; also read by storage/cap_room.py. An ended run makes no
# more calls, so its open intent holds nothing; a call in flight or killed counts whatever the run's state.
INTENT_HOLDS_USD = (
    "i.orphaned_usd + CASE WHEN i.state = 'calling' THEN i.usd"
    " WHEN i.state = 'open' AND NOT r.terminal"
    " AND i.updated_at > now() - make_interval(secs => %(open_ttl)s) THEN i.usd ELSE 0 END"
)
_HELD = (
    f"SELECT coalesce(sum({INTENT_HOLDS_USD}), 0) FROM call_intents i JOIN repair_runs r ON r.run_id = i.run_id"  # noqa: S608 (fixed text)
    " WHERE i.updated_at > now() - make_interval(secs => %(day)s)"
    " AND (%(kind)s = 'all'"
    "  OR (%(kind)s = 'repo' AND lower(r.repo) = %(key)s)"
    "  OR (%(kind)s = 'account' AND r.account_id::text = %(key)s))"
)
_RESERVED = (
    "SELECT coalesce(sum(s.usd), 0) FROM spend_reservations s JOIN repair_runs r ON r.run_id = s.run_id"
    " WHERE s.call_key <> %(other)s AND NOT r.terminal AND s.created_at > now() - make_interval(secs => %(ttl)s)"
    " AND (%(kind)s = 'all'"
    "  OR (%(kind)s = 'repo' AND lower(r.repo) = %(key)s)"
    "  OR (%(kind)s = 'account' AND r.account_id::text = %(key)s))"
)


def _float(row: tuple[object, ...] | None) -> float:
    value = row[0] if row else 0
    return float(value) if isinstance(value, (Decimal, int, float)) else 0.0


def committed(conn: Conn, cap: Cap, *, other_than: str = "") -> float:
    """What the cap's scope has paid or holds now. Reservations of the call `other_than` are left out."""
    params = {
        "kind": cap.kind,
        "key": cap.key,
        "day": DAY_S,
        "open_ttl": OPEN_TTL_S,
        "other": other_than,
        "ttl": RESERVATION_TTL_S,
    }
    return sum(_float(conn.execute(sql, params).fetchone()) for sql in (_PAID, _HELD, _RESERVED))


def over(conn: Conn, caps: tuple[Cap, ...], *, adding: float, other_than: str = "") -> tuple[Cap | None, float]:
    """The cap that `adding` more would pass, and what its scope has committed; (None, tightest seen) if
    none. `seen` is what the scope with the least room left has committed."""
    tightest: tuple[float, float] | None = None
    for cap in caps:
        seen = committed(conn, cap, other_than=other_than)
        if seen + adding > cap.usd + EPS_USD:
            return cap, seen
        room = cap.usd - seen
        if tightest is None or room < tightest[0]:
            tightest = (room, seen)
    return None, (tightest[1] if tightest else 0.0)
