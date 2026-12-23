"""The daily caps as the admission reads them (storage/cap_room.py), built from the service's settings at its start."""

import logging

from ddra.core.config import Settings
from ddra.core.repo_settings import RepoPolicy
from ddra.storage.cap_room import CapGate, too_small
from ddra.storage.spend_scope import Cap
from ddra.workflows.first_call import opening_call_usd, start_room_usd
from ddra.workflows.runtime import spend_caps

log = logging.getLogger(__name__)


def build(cfg: Settings, policy: RepoPolicy) -> CapGate | None:
    """None when no daily cap is set. Logs an error for each cap that is smaller than one model call, and a
    warning for one smaller than a whole run may need."""
    caps = every_cap(cfg, policy)
    if not caps:
        return None
    need = opening_call_usd(cfg.model, fallback=cfg.model_fallback)
    start = start_room_usd(cfg.model, fallback=cfg.model_fallback)
    for cap in caps:
        if too_small(cap, need):
            log.error(
                "the daily cap of %s ($%.2f) is smaller than one model call can cost ($%.2f with %s): every run under"
                " it ends NEEDS_HUMAN daily_cap without a repair. Raise it",
                cap.label,
                cap.usd,
                need,
                cfg.model,
            )
        elif too_small(cap, start):
            log.warning(
                "the daily cap of %s ($%.2f) is smaller than what a whole run may need ($%.2f with %s): one run at a"
                " time, only when nothing was spent in 24 hours, and it may still end NEEDS_HUMAN daily_cap",
                cap.label,
                cap.usd,
                start,
                cfg.model,
            )
    return CapGate(lambda repo, account: spend_caps(cfg.budget_usd_per_day, policy, repo, account), need, start)


def every_cap(cfg: Settings, policy: RepoPolicy) -> list[Cap]:
    found = [Cap("all", cfg.budget_usd_per_day)] if cfg.budget_usd_per_day is not None else []
    found += [Cap("account", a.daily_budget_usd, k) for k, a in policy.accounts.items() if a.daily_budget_usd]
    found += [Cap("repo", r.daily_budget_usd, k.lower()) for k, r in policy.repos.items() if r.daily_budget_usd]
    return found
