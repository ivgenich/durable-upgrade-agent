"""Why the runs of the last 24 hours ended, and how long runs took. Read from the database at each refresh.

Times are quantile gauges and a count, not a Prometheus histogram. A histogram's buckets are counters: they may only
grow, and Prometheus takes a smaller number for a restart. These numbers cover a window that moves, so runs also
leave it. The quantiles are times that runs really took (nearest rank, no value in between), and quantile="1" is the
longest one: with a few runs a day a higher quantile than 0.9 would only be another name for it. Quantiles of two
services cannot be added or averaged.

With no run in the window the times are absent and the count is 0.
"""

import math
from collections import Counter

from ddra.app import end_reasons
from ddra.app.metrics_text import Metric, Sample, by_label
from ddra.mac.report import DAY_S
from ddra.storage import run_window
from ddra.storage.db import Conn

QUANTILES = (0.5, 0.9, 1.0)
PROPOSAL, END = "proposal", "end"


def nearest_rank(ordered: list[float], q: float) -> float:
    """The smallest value that at least the share `q` of the values does not exceed. `ordered` is not empty."""
    return ordered[max(math.ceil(q * len(ordered)), 1) - 1]


def read(conn: Conn) -> list[Metric]:
    ended = run_window.ended(conn, DAY_S)
    times = {PROPOSAL: sorted(run_window.proposed(conn, DAY_S)), END: sorted(e.seconds for e in ended)}
    reasons = Counter(end_reasons.label(e.reason) for e in ended)
    return [
        by_label(
            "ddra_runs_ended_by_reason_24h",
            "gauge",
            "Runs that ended in the last 24 h, by reason.",
            "reason",
            {name: reasons[name] for name in end_reasons.LABELS},
        ),
        Metric(
            "ddra_run_duration_seconds_24h",
            "gauge",
            "Seconds from a run's creation to its proposal or its end, for those reached in the last 24 h.",
            [
                Sample(round(nearest_rank(values, q), 3), (("quantile", f"{q:g}"), ("until", until)))
                for until, values in times.items()
                if values
                for q in QUANTILES
            ],
        ),
        by_label(
            "ddra_run_duration_runs_24h",
            "gauge",
            "How many runs ddra_run_duration_seconds_24h is computed from.",
            "until",
            {until: len(values) for until, values in times.items()},
        ),
    ]
