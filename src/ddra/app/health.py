"""/healthz verdict from plain inputs: no I/O here, so every rule has a unit test (app/health_probe.py reads them).

Checks: the database answers; the instance lock is still held by this process; the drain loop and the poller (when
there is one) ticked recently; the sandbox runtime check passes (only when DDRA_REQUIRE_SANDBOX_RUNTIME is set).

Thresholds. The drain loop ticks every few seconds (5 s by default); a pass that also runs the reaper and the inbox
sweep touches every active run, so it may take longer. DRAIN_STALE_MIN_S (5 min) without a tick means the loop is
stuck, not slow. The poller sleeps its interval after each pass and a pass lists every repo, so it may tick as late
as one interval plus one pass: it is stale after two intervals plus POLL_GRACE_S. These are design choices, not
measured pass times.

A failing check names a short fixed reason, never an exception text: the body is served to anyone on localhost.
"""

from dataclasses import dataclass

DRAIN_STALE_MIN_S = 300.0
DRAIN_STALE_INTERVALS = 3
POLL_GRACE_S = 300.0
OK = "ok"


@dataclass(frozen=True)
class Inputs:
    database_ok: bool
    lock_held: bool | None  # None: not asked (the database did not answer)
    drain_age_s: float | None  # None: no tick yet
    drain_interval_s: float
    poll_age_s: float | None
    poll_interval_s: float | None  # None: no poller in this mode
    sandbox: str  # "ok", "off" (no runtime required) or a short reason it fails


def drain_stale_after(interval_s: float) -> float:
    return max(DRAIN_STALE_MIN_S, DRAIN_STALE_INTERVALS * interval_s)


def poll_stale_after(interval_s: float) -> float:
    return 2 * interval_s + POLL_GRACE_S


def _loop(age_s: float | None, stale_after_s: float) -> str:
    if age_s is None:
        return "no pass yet"
    if age_s > stale_after_s:
        return f"last pass {age_s:.0f} s ago (limit {stale_after_s:.0f} s)"
    return OK


def checks(i: Inputs) -> dict[str, str]:
    """Each check's name -> "ok", "off" (not used in this mode) or a short reason it fails."""
    out = {"database": OK if i.database_ok else "no answer"}
    if i.lock_held is None:
        out["instance_lock"] = "unknown (database did not answer)"
    else:
        out["instance_lock"] = OK if i.lock_held else "not held"
    out["drain_loop"] = _loop(i.drain_age_s, drain_stale_after(i.drain_interval_s))
    if i.poll_interval_s is None:
        out["poll_loop"] = "off"
    else:
        out["poll_loop"] = _loop(i.poll_age_s, poll_stale_after(i.poll_interval_s))
    out["sandbox_runtime"] = i.sandbox
    return out


def healthy(found: dict[str, str]) -> bool:
    return all(v in (OK, "off") for v in found.values())


def body(found: dict[str, str]) -> dict[str, object]:
    failing = sorted(k for k, v in found.items() if v not in (OK, "off"))
    return {"status": "ok" if not failing else "fail", "failing": failing, "checks": found}
