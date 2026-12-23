"""Whether a daily cap a retried run would spend under has room for that run's first model call.

The caps are the ones the run's workflow checks before every model call (workflows/runtime.py, spend_caps_for): all
runs, the account that holds the repo, the repo. A call is refused when what the cap's scope committed in the last
24 hours plus the call's reservation passes the cap (storage/spend.py). This is an early filter with the same rule:
it uses a lower bound of one call's reservation (admin/retry_call_usd.py), and counts that much for every run made
earlier in the same batch. The service holds a waiting run until its caps have room (storage/cap_room.py) and the
workflow still checks every call; this keeps `runs retry` from making a run that could only wait.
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


def full(conn: Conn, scopes: tuple[Cap, ...], need: float, batch: dict[Cap, float]) -> str | None:
    """Why the run cannot make its first call now (the first cap without `need` left), or None. `batch`: what runs
    made earlier in this batch will reserve, per cap."""
    for cap in scopes:
        seen = committed(conn, cap)
        held = batch.get(cap, 0.0)
        if seen + held + need > cap.usd + EPS_USD:
            made = f" + ${held:.2f} for runs made now" if held else ""
            return (
                f"capped: {cap.label} used ${seen:.2f}{made} of its ${cap.usd:.2f} in the last 24 hours;"
                f" a first call reserves at least ${need:.2f}"
            )
    return None


def hold(batch: dict[Cap, float], scopes: tuple[Cap, ...], need: float) -> None:
    """Count one more run's first call against each of its caps."""
    for cap in scopes:
        batch[cap] = batch.get(cap, 0.0) + need
