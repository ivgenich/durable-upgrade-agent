"""Daily caps in effect for the repo (all runs, its account, the repo itself) and what each has spent in the last 24
hours, read with the service's own query (storage/spend_scope.committed) on a read-only connection."""

import psycopg

from ddra.admin.doctor.db_read import one_line
from ddra.admin.doctor.facts import Facts
from ddra.admin.doctor.result import Line, fail, ok, warn
from ddra.storage.spend_scope import EPS_USD, Cap, committed


def caps_for(f: Facts) -> list[Cap]:
    """The caps a call of this repo's run must fit, as workflows/runtime.Runtime.spend_caps_for builds them."""
    caps: list[Cap] = []
    if f.settings.budget_usd_per_day is not None:
        caps.append(Cap("all", f.settings.budget_usd_per_day))
    if f.policy is not None:
        if (usd := f.policy.account_budget(f.account_id)) is not None:
            caps.append(Cap("account", usd, str(f.account_id)))
        if (usd := f.policy.repo_budget(f.name)) is not None:
            caps.append(Cap("repo", usd, f.name.lower()))
    return caps


def caps(f: Facts) -> Line:
    found = caps_for(f)
    if f.settings.budget_usd_per_day is None:
        return fail(
            "caps",
            "no DDRA_BUDGET_USD_PER_DAY: ddra-serve does not start without a daily budget",
            "set DDRA_BUDGET_USD_PER_DAY (docs/SETTINGS.md)",
        )
    s = f.settings
    per_run = f"per run ${s.budget_usd_per_run:.2f}, {s.max_llm_calls} model calls, {s.max_tool_calls} tool calls"
    listed = per_run + "; daily: " + ", ".join(f"{c.label} ${c.usd:.2f}" for c in found)
    if f.db is None:
        return warn("caps", f"{listed}; spend not read: {f.db_error}", "run doctor where the database is reachable")
    try:
        spent = [(c, committed(f.db, c)) for c in found]
        f.db.rollback()
    except psycopg.Error as exc:
        f.db.rollback()
        why = one_line(exc, f.settings.database_url)
        return warn("caps", f"{listed}; spend not read: {why}", "check the database and its migrations")
    shown = per_run + "; last 24 h: " + ", ".join(f"{c.label} ${usd:.2f} of ${c.usd:.2f}" for c, usd in spent)
    full = [c.label for c, usd in spent if c.usd - usd <= EPS_USD]
    if full:
        return fail(
            "caps",
            f"capped now ({', '.join(full)}); {shown}. A run stops before its next model call (agent_budget)",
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
