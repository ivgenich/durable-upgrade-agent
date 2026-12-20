"""Whether a daily cap a retried run would spend under has no room left now.

The caps are the ones the run's workflow checks before every model call (workflows/runtime.py, spend_caps_for): all
runs, the account that holds the repo, the repo. The workflow still checks them on every call; this check only
keeps `runs retry` from making a run that would stop at its first call.
"""

from ddra.core.repo_settings import RepoPolicy
from ddra.storage.db import Conn
from ddra.storage.spend_scope import EPS_USD, Cap, committed


def caps(policy: RepoPolicy, daily_usd: float, repo: str, account_id: int | None) -> tuple[Cap, ...]:
    found = [Cap("all", daily_usd)]
    if (usd := policy.account_budget(account_id)) is not None:
        found.append(Cap("account", usd, str(account_id)))
    if (usd := policy.repo_budget(repo)) is not None:
        found.append(Cap("repo", usd, repo.lower()))
    return tuple(found)


def full(conn: Conn, scopes: tuple[Cap, ...]) -> str | None:
    """Why no run can spend now (the first cap with no room), or None."""
    for cap in scopes:
        seen = committed(conn, cap)
        if seen >= cap.usd - EPS_USD:
            return f"capped: {cap.label} used ${seen:.2f} of its ${cap.usd:.2f} in the last 24 hours"
    return None
