"""Daily caps in effect for the repo (all runs, its account, the repo itself) and what each has spent in the last 24
hours, read with the service's own query (storage/spend_scope.committed) on a read-only connection."""

import psycopg

from ddra.admin.doctor.db_read import MIGRATE, one_line
from ddra.admin.doctor.facts import Facts
from ddra.admin.doctor.result import Line, fail, ok, warn
from ddra.admin.retry_call_usd import first_call_usd
from ddra.storage.spend_scope import EPS_USD, Cap, committed
from ddra.workflows.runtime import spend_caps


def caps_for(f: Facts) -> list[Cap]:
    """The caps a call of this repo's run must fit, built by the service's own workflows/runtime.spend_caps."""
    return list(spend_caps(f.settings.budget_usd_per_day, f.policy, f.name, f.account_id))


def caps(f: Facts) -> Line:
    found = caps_for(f)
    if f.settings.budget_usd_per_day is None:
        return fail(
            "caps",
            "no DDRA_BUDGET_USD_PER_DAY: ddra-serve does not start without a daily budget",
            "set DDRA_BUDGET_USD_PER_DAY (docs/SETTINGS.md). If the service has one, doctor is not reading its"
            " settings: run it as the service's own user, with its environment",
        )
    s = f.settings
    per_run = f"per run ${s.budget_usd_per_run:.2f}, {s.max_llm_calls} model calls, {s.max_tool_calls} tool calls"
    listed = per_run + "; daily: " + ", ".join(f"{c.label} ${c.usd:.2f}" for c in found)
    if f.db is None:
        return warn("caps", f"{listed}; spend not read: {f.db_error}", "run doctor where the database is reachable")
    if f.schema_note:
        return warn("caps", f"{listed}; spend not read: {f.schema_note}", MIGRATE)
    try:
        spent = [(c, committed(f.db, c)) for c in found]
        f.db.rollback()
    except psycopg.Error as exc:
        f.db.rollback()
        why = one_line(exc, f.settings.database_url)
        return warn("caps", f"{listed}; spend not read: {why}", "check the database and its migrations")
    shown = per_run + "; last 24 h: " + ", ".join(f"{c.label} ${usd:.2f} of ${c.usd:.2f}" for c, usd in spent)
    # The service refuses a call when spend plus the call's reservation passes a cap (spend_scope.over).
    first = first_call_usd(s.model, fallback=s.model_fallback)
    full = [c.label for c, usd in spent if c.usd - usd < first - EPS_USD]
    if full:
        return fail(
            "caps",
            f"capped now ({', '.join(full)}): less room than a first model call reserves (${first:.2f}); {shown}."
            " A run stops before its next model call (agent_budget)",
            "wait as the 24-hour window moves on, or raise the cap in the settings and restart",
        )
    tight = [c.label for c, usd in spent if c.usd - usd < s.budget_usd_per_run]
    if tight:
        return warn(
            "caps",
            f"less room than one run's budget in {', '.join(tight)}; {shown}",
            "a run may stop part-way (agent_budget); see docs/RUNBOOK.md, Runaway spend",
        )
    return ok("caps", shown)
