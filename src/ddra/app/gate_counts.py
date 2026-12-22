"""ddra_gate_findings_total: how many runs each gate finding stopped, or was shown on, since this process started.

A real counter, kept in this process: each refresh adds the transitions recorded since the refresh before it
(storage/gate_events.py). A count of the stored rows would be a gauge: `ddra-admin prune --export-audit` deletes
audit rows, and Prometheus would read the smaller number as a restart. It also keeps a refresh cheap, since it reads
the runs changed in the last minutes and not the whole history.

It starts at the time the process took its instance lock, so what ended before the initial scrape counts too, as in
ddra_runs_ended_total. A row's created_at is its transaction's start, so a row can become visible after a later one:
each refresh reads OVERLAP before the last one again, or from the start of the oldest transaction that was open then, at
most WINDOW back. Rows already counted are skipped by id.

One refresh reads at most WINDOW. After a long time without a scrape the counts catch up over several refreshes, so
no read grows until it hits the statement timeout, which every later refresh would then hit too.
"""

from collections import Counter
from datetime import datetime, timedelta

from ddra.app import gate_codes
from ddra.app.metrics_text import Metric, Sample
from ddra.storage import gate_events
from ddra.storage.db import Conn

OVERLAP = timedelta(minutes=10)
WINDOW = timedelta(days=1)
NAME = "ddra_gate_findings_total"
HELP = "Runs a gate finding stopped (blocked) or was shown on (warned, note), by code, since the instance lock."


class GateCounts:
    """One per process, used by one refresh at a time (app/single_flight.py)."""

    def __init__(self) -> None:
        self._counts: Counter[tuple[str, str]] = Counter()
        self._read_to: datetime | None = None
        self._again_from: datetime | None = None  # the next read starts here
        self._seen: dict[int, datetime] = {}  # event id -> its time, for the events since _again_from

    def update(self, conn: Conn, since: datetime) -> None:
        """Add what was recorded since the last update, or since `since` (the lock's time) on the initial one, at most
        WINDOW of it. A failed read changes nothing, so the next one covers it."""
        start = since if self._again_from is None else self._again_from
        now = gate_events.now(conn)
        # Asked before the events are read: a transaction that ends in between is seen by one of the two.
        open_since = gate_events.oldest_open(conn)
        unread = since if self._read_to is None else max(since, self._read_to - OVERLAP)
        until = min(now, unread + WINDOW)
        end = until if until < now else now + OVERLAP  # caught up: a row may be a moment newer than `now`
        for e in gate_events.between(conn, start, end, sorted(gate_codes.RULES)):
            if e.id in self._seen:
                continue
            self._seen[e.id] = e.at
            series = {gate_codes.label(gate_codes.BLOCKED, c) for c in e.blocked}
            series |= {gate_codes.label(gate_codes.WARNED, c) for c in e.warned}
            self._counts.update(series)  # a set: a run counts once per series, however many files a code names
        again = min(until - OVERLAP, open_since or until)
        self._read_to = until
        # Never before `start`: what is older was dropped from _seen and would count twice.
        self._again_from = again = max(start, again, until - WINDOW)
        self._seen = {i: at for i, at in self._seen.items() if at >= again}

    def metric(self) -> Metric:
        """Every series, 0 included: Prometheus sees the step from 0 to 1 only if the 0 was there."""
        samples = [
            Sample(float(self._counts[outcome, code]), (("code", code), ("outcome", outcome)))
            for outcome, code in gate_codes.SERIES
        ]
        return Metric(NAME, "counter", HELP, samples)
