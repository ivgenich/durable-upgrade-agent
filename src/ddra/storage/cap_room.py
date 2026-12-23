"""Which daily cap has no room for a new run, read once per admission pass (storage/admission.py).

A waiting run is held while a cap that applies to it (all runs, its account, its repo) has less room than a whole run
is expected to need (`CapGate.start_usd`). Room for one call is not enough: the run would pay for a few calls, meet
the cap again and end with nothing. Room is the cap minus what its scope has paid or holds, as the caps themselves
count it (storage/spend_scope.py), minus what each run at work may still need: `start_usd` less what it has paid, at
least one call, less what it holds now. So runs admitted together, or in passes a few seconds apart, do not count the
same room, and a new run does not take the room a started one needs next. This is a forecast: each call still reserves
its own room under the caps' lock, and a run that costs more than expected can still end `daily_cap`.

A cap between one call and `start_usd` has room for a run when nothing of it is used.

Two queries per pass, whatever the number of waiting runs: the window's spend grouped by repo and account, and the
runs at work before their last call. Neither runs when no run waits.

A waiting run has no account yet: its repair records it (repair_runs.account_id). The account comes from the runs of
the window: the repo's newest, else its owner's newest. With no such run the account is not known, and the run is
not held by an account cap; its calls are still checked against that cap.

A cap smaller than one call never has room, so waiting for it would never end. It holds no run (another cap still
may): the run starts, ends NEEDS_HUMAN `daily_cap` at its opening call and says so on the PR. The service logs such a
cap at its start, and doctor fails on it.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from ddra.core.states import State
from ddra.storage.call_intents import OPEN_TTL_S
from ddra.storage.db import Conn
from ddra.storage.spend_scope import DAY_S, EPS_USD, INTENT_HOLDS_USD, RESERVATION_TTL_S, Cap

BEFORE_CALLS_END = (State.RECEIVED, State.PREFLIGHT, State.REPAIRING)  # a model call may still come

_COMMITTED = (
    "SELECT lower(r.repo), r.account_id, sum(x.usd), max(r.created_at) FROM ("  # noqa: S608 (fixed text)
    " SELECT run_id, usd FROM usage_records WHERE created_at > now() - make_interval(secs => %(day)s)"
    f" UNION ALL SELECT i.run_id, {INTENT_HOLDS_USD} FROM call_intents i JOIN repair_runs r ON r.run_id = i.run_id"
    "  WHERE i.updated_at > now() - make_interval(secs => %(day)s)"
    " UNION ALL SELECT s.run_id, s.usd FROM spend_reservations s JOIN repair_runs r ON r.run_id = s.run_id"
    "  WHERE NOT r.terminal AND s.created_at > now() - make_interval(secs => %(ttl)s)"
    ") x JOIN repair_runs r ON r.run_id = x.run_id GROUP BY 1, 2"
)
# A run at work: what it has paid, and what it holds now for a call.
_WORKING = (
    "SELECT lower(r.repo), r.account_id, r.created_at,"
    " (SELECT coalesce(sum(u.usd), 0) FROM usage_records u WHERE u.run_id = r.run_id),"
    " (SELECT coalesce(sum(s.usd), 0) FROM spend_reservations s WHERE s.run_id = r.run_id"
    "   AND s.created_at > now() - make_interval(secs => %(ttl)s))"
    " + (SELECT coalesce(sum(i.usd), 0) FROM call_intents i WHERE i.run_id = r.run_id"
    "   AND (i.state = 'calling' AND i.updated_at > now() - make_interval(secs => %(day)s)"
    "    OR i.state = 'open' AND i.updated_at > now() - make_interval(secs => %(open_ttl)s)))"
    " FROM repair_runs r WHERE NOT r.terminal AND NOT r.waiting AND r.state = ANY(%(states)s)"
)


@dataclass(frozen=True)
class CapGate:
    caps_for: Callable[[str, int | None], tuple[Cap, ...]]  # (repo, account id) -> the caps its calls must fit
    need_usd: float  # what a run's opening model call is expected to reserve
    start_usd: float  # the room a new run waits for: what a whole run is expected to need, at least need_usd


class Room:
    """The room under every cap at one moment. `take` counts a run admitted in this pass."""

    def __init__(self, conn: Conn, gate: CapGate) -> None:
        self._gate = gate
        self._used: dict[tuple[str, str], float] = {}  # (cap kind, key) -> committed or spoken for
        self._account: dict[str, tuple[datetime, int]] = {}  # repo, or "owner/" -> its newest run's time and account
        params = {
            "day": DAY_S,
            "ttl": RESERVATION_TTL_S,
            "open_ttl": OPEN_TTL_S,
            "states": [s.value for s in BEFORE_CALLS_END],
        }
        committed: list[tuple[Any, ...]] = conn.execute(_COMMITTED, params).fetchall()
        working: list[tuple[Any, ...]] = conn.execute(_WORKING, params).fetchall()
        for repo, account, at in [(r, a, at) for r, a, _usd, at in committed] + [w[:3] for w in working]:
            if account is not None:
                self._learn(repo, at, account)
                self._learn(_owner(repo), at, account)
        for repo, account, usd, _at in committed:
            self._add(repo, account, float(usd))  # a run with no account counts under none, as in spend_scope
        for repo, account, _at, paid, holds in working:
            may_need = max(gate.need_usd, gate.start_usd - float(paid))
            more = max(0.0, may_need - float(holds))  # what it holds is in `committed`
            self._add(repo, account if account is not None else self._account_of(repo), more)

    def full(self, repo: str) -> Cap | None:
        """The cap that holds a new run of `repo`, or None: it may start."""
        for cap in self._gate.caps_for(repo, self._account_of(repo.lower())):
            if too_small(cap, self._gate.need_usd):
                continue  # waiting for it would never end (module docstring)
            if cap.usd - self._used.get((cap.kind, cap.key), 0.0) + EPS_USD < room_needed(cap, self._gate.start_usd):
                return cap
        return None

    def take(self, repo: str) -> None:
        self._add(repo.lower(), self._account_of(repo.lower()), self._gate.start_usd)

    def _add(self, repo: str, account: int | None, usd: float) -> None:
        keys = [("all", ""), ("repo", repo)]
        if account is not None:
            keys.append(("account", str(account)))
        for key in keys:
            self._used[key] = self._used.get(key, 0.0) + usd

    def _learn(self, name: str, at: datetime, account: int) -> None:
        if name not in self._account or self._account[name][0] < at:
            self._account[name] = (at, account)

    def _account_of(self, repo: str) -> int | None:
        found = self._account.get(repo) or self._account.get(_owner(repo))
        return found[1] if found else None


def too_small(cap: Cap, need_usd: float) -> bool:
    """A cap that could not fit one model call even with nothing spent."""
    return cap.usd + EPS_USD < need_usd


def room_needed(cap: Cap, start_usd: float) -> float:
    """The room under `cap` a new run waits for: all of a cap that is smaller than `start_usd`."""
    return min(start_usd, cap.usd)


def _owner(repo: str) -> str:
    return repo.partition("/")[0] + "/"
