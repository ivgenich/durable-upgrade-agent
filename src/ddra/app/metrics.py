"""/metrics content: the 24-hour report's numbers (mac/report.py gather), a few inbox and run reads, and the
process's own state.

Labels: `cap` (all, account or repo) on ddra_runs_held_by_cap; `state`, a run state from core/states.py (13 fixed
values); on ddra_gate_findings_total `code` and `outcome` from the fixed lists in app/gate_codes.py; `reason` from the
fixed list in app/end_reasons.py; `until` and `quantile` from app/run_metrics.py; `kind` from core/outside_calls.py; and
the installed `version`. No repository, PR or run id labels: they grow with use (high cardinality), and the endpoint is
served to anyone on localhost, so it carries nothing beyond counts, ages, money totals and the version.

Spend uses the last 24 hours, the same window as the daily cap (storage/spend.py) and `ddra-mac report`.
The counters count runs from the database since this process took its instance lock (by the database's clock,
before any start-up work); runs started by `ddra-live` on the same database count too. ddra_spend_usd_24h is the
paid usage only: the daily cap also counts the worst case of calls in flight (storage/spend.py).
"""

import logging
import time
from collections.abc import Callable
from datetime import datetime

import psycopg

from ddra.app import run_metrics
from ddra.app.metrics_text import Metric, Sample, by_label, counter, gauge
from ddra.app.ops_state import OpsState
from ddra.core import version
from ddra.core.outside_calls import GITHUB, MODEL
from ddra.core.states import TERMINAL, State
from ddra.mac import held_runs, report
from ddra.sandbox import check_limits
from ddra.storage import ops_reads
from ddra.storage.db import Conn

log = logging.getLogger(__name__)

ACTIVE_STATES = [s.value for s in State if s not in TERMINAL]
END_STATES = sorted(s.value for s in TERMINAL)


def _filled(found: dict[str, int], states: list[str]) -> dict[str, int]:
    return {s: found.get(s, 0) for s in states}


def from_database(conn: Conn, state: OpsState) -> list[Metric]:
    s = report.gather(conn, daily_cap_usd=state.daily_cap_usd)
    out = [
        by_label(
            "ddra_runs_active", "gauge", "Runs not finished, by state.", "state", _filled(s.active, ACTIVE_STATES)
        ),
        by_label(
            "ddra_runs_ended_24h",
            "gauge",
            "Runs that ended in the last 24 h, by end state.",
            "state",
            _filled(s.ended, END_STATES),
        ),
        gauge("ddra_runs_stuck", "Runs not finished with no step for 2 h (as ddra-mac report).", len(s.stuck)),
        gauge(
            "ddra_spend_usd_24h",
            "Paid model usage in the last 24 h, USD; the daily cap also counts calls in flight.",
            s.spend_usd,
        ),
        gauge("ddra_daily_cap_usd", "The daily spend cap, USD (absent when none is set).", s.daily_cap_usd),
        gauge(
            "ddra_repo_settings_self_owned",
            "1 when DDRA_REPO_SETTINGS_SELF_OWNED is on: the service's own user may change its settings file.",
            1 if state.settings_self_owned else 0,
        ),
        gauge(
            "ddra_heartbeat_age_seconds",
            "Seconds since the service's last heartbeat row.",
            None if s.beat is None else s.beat.age_s,
        ),
        gauge(
            "ddra_runs_waiting",
            "Runs made and not started (the active-run limit, a daily cap, or a repo off the list); counted in"
            " ddra_runs_active too.",
            ops_reads.runs_waiting(conn),
        ),
        by_label(
            "ddra_runs_held_by_cap",
            "gauge",
            "Waiting runs held until a daily cap has room, by whose cap; counted in ddra_runs_waiting too.",
            "cap",
            held_runs.by_kind(s.held),
        ),
        gauge(
            "ddra_inbox_unprocessed",
            "Inbox deliveries stored and not processed yet.",
            ops_reads.inbox_unprocessed(conn),
        ),
        gauge(
            "ddra_last_delivery_age_seconds",
            "Seconds since the newest inbox row (webhook or poll event).",
            ops_reads.last_delivery_age_s(conn),
        ),
    ]
    since = state.lock.started_at if state.lock is not None else (s.beat.started_at if s.beat else None)
    if since is not None:
        started, ended = ops_reads.runs_since(conn, since)
        out += [
            counter("ddra_runs_started_total", "Runs created since this process took its instance lock.", started),
            counter(
                "ddra_runs_ended_total",
                "Runs that reached an end state since this process took its instance lock.",
                ended,
            ),
            *_or_left_out(conn, "gate findings", lambda: _gate_findings(conn, state, since)),
        ]
    out += _or_left_out(conn, "run reasons and times", lambda: run_metrics.read(conn))
    conn.commit()
    return out


def _or_left_out(conn: Conn, what: str, read: Callable[[], list[Metric]]) -> list[Metric]:
    """The metrics `read` gives, left out when it fails and the connection still works (a statement timeout, say). The
    database answered every other read, so its numbers and ddra_database_up stay. Absent, not old numbers: those
    would read as "nothing happened". A lost connection is the caller's."""
    try:
        with conn.transaction():  # a savepoint: the failed read does not spoil the rest of the refresh
            return read()
    except psycopg.Error as exc:
        if conn.closed:
            raise
        log.warning("%s left out of /metrics: %s", what, type(exc).__name__)
        return []


def _gate_findings(conn: Conn, state: OpsState, since: datetime) -> list[Metric]:
    """After a failed read the next refresh covers the same time."""
    state.gate_counts.update(conn, since)
    return [state.gate_counts.metric()]


def from_process(state: OpsState, *, now: Callable[[], float] = time.monotonic) -> list[Metric]:
    t = now()
    return [
        Metric(
            "ddra_build_info",
            "gauge",
            "Always 1; the label is the installed version.",
            [Sample(1.0, (("version", version.installed()),))],
        ),
        by_label(
            "ddra_github_errors_total",
            "counter",
            "Failed requests to GitHub since the process started, by kind.",
            "kind",
            GITHUB.failures(),
        ),
        by_label(
            "ddra_model_errors_total",
            "counter",
            "Failed model calls since the process started, by kind; each retry that fails counts.",
            "kind",
            MODEL.failures(),
        ),
        gauge(
            "ddra_github_last_contact_age_seconds",
            "Seconds since GitHub last did what the service asked, or since the start (absent with no repo listed).",
            state.github_contact_age_s(),
        ),
        gauge("ddra_drain_pass_age_seconds", "Seconds since the inbox drain loop's last pass.", state.drain_age_s(t)),
        gauge(
            "ddra_poll_pass_age_seconds",
            "Seconds since the poller's last pass (absent without a poller).",
            state.poll_age_s(t),
        ),
        gauge("ddra_sandbox_slots_in_use", "Check containers holding a sandbox slot now.", check_limits.in_use()),
        gauge("ddra_sandbox_slots", "Sandbox slots (DDRA_MAX_CONCURRENT_CHECKS).", check_limits.max_concurrent()),
        gauge("ddra_install_slots_in_use", "Installs holding an install slot now.", check_limits.installs_in_use()),
        gauge("ddra_install_slots", "Install slots (DDRA_MAX_CONCURRENT_INSTALLS).", check_limits.max_installs()),
        gauge(
            "process_start_time_seconds",
            "Start time of the process since the Unix epoch, in seconds.",
            state.started_at,
        ),
    ]
