"""The repo's runs in the database: waiting for a place under DDRA_MAX_ACTIVE_RUNS, parked while the repo is off
the allowlist or held by a daily cap (storage/admission.py), and reopens refused (storage/reopen_guard.py).
Read-only."""

from collections import Counter

import psycopg

from ddra.admin.doctor.db_read import MIGRATE, one_line
from ddra.admin.doctor.facts import Facts
from ddra.admin.doctor.result import Line, ok, warn
from ddra.mac import report
from ddra.storage import admission
from ddra.storage.reopen_guard import MAX_RUNS_PER_HEAD, REFUSED_AUDIT

_ACTIVE = "SELECT count(*) FROM repair_runs WHERE lower(repo) = lower(%s) AND NOT terminal"
_REOPENS = (
    "SELECT count(*) FROM audit_events WHERE kind = %s AND lower(data->>'repo') = lower(%s)"
    " AND created_at > now() - interval '7 days'"
)


def queue(f: Facts) -> Line:
    if f.db is None:
        return warn("queue", f"runs not read: {f.db_error}", "run doctor where the database is reachable")
    if f.schema_note:
        return warn("queue", f"runs not read: {f.schema_note}", MIGRATE)
    try:
        row = f.db.execute(_ACTIVE, (f.name,)).fetchone()
        active = int(str(row[0])) if row else 0
        ids = {run for run, repo in admission.waiting(f.db) if repo.lower() == f.name.lower()}
        waiting = len(ids)
        held = Counter(h.cap for h in report.waiting_runs(f.db)[3] if h.run_id in ids)
        working = admission.working(f.db)
        reopens_row = f.db.execute(_REOPENS, (REFUSED_AUDIT, f.name)).fetchone()
        reopens = int(str(reopens_row[0])) if reopens_row else 0
        f.db.rollback()
    except psycopg.Error as exc:
        f.db.rollback()
        why = one_line(exc, f.settings.database_url)
        return warn("queue", f"runs not read: {why}", "check the database and its migrations")
    limit = f.settings.active_runs_limit
    notes: list[str] = []
    if waiting and f.policy is not None and not f.policy.allows(f.name):
        notes.append(f"{waiting} run(s) parked: the repo is off the list (waiting_unlisted); they start once listed")
    elif waiting > held.total() and working >= limit:
        notes.append(
            f"{waiting - held.total()} run(s) wait for a place: {working} of {limit} do work (DDRA_MAX_ACTIVE_RUNS)"
        )
    if held:
        caps = ", ".join(f"{cap} {n}" for cap, n in sorted(held.items()))
        notes.append(f"{held.total()} run(s) held by a daily cap ({caps}); they start once it has room")
    if reopens:
        limit_text = f"a head gets at most {MAX_RUNS_PER_HEAD} runs (outage endings not counted)"
        notes.append(f"{reopens} reopen(s) refused in 7 days ({REFUSED_AUDIT}: {limit_text})")
    summary = f"{active} active run(s), {waiting} waiting; {working} of {limit} places in use"
    if notes:
        return warn("queue", f"{summary}. " + "; ".join(notes), "see docs/OPERATIONS.md, Load limits")
    return ok("queue", summary)
