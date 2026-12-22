"""What /healthz and /metrics read from the running service: its loops, its lock and a few settings."""

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from ddra.app.gate_counts import GateCounts
from ddra.app.instance_lock import InstanceLock
from ddra.core.outside_calls import GITHUB


class Ticking(Protocol):
    """The drain loop and the poller: `last_pass_at` is time.monotonic() at the end of the last pass, or None."""

    last_pass_at: float | None


@dataclass
class OpsState:
    database_url: str
    drainer: Ticking
    drain_interval_s: float
    poller: Ticking | None = None
    poll_interval_s: float | None = None
    sandbox_runtime: str = "runc"
    require_sandbox_runtime: str | None = None
    daily_cap_usd: float | None = None
    settings_self_owned: bool = False  # DDRA_REPO_SETTINGS_SELF_OWNED on: the service can change its own limits
    started_at: float = field(default_factory=time.time)  # unix time, for process_start_time_seconds
    lock: InstanceLock | None = None  # set by the start-up once the lock is taken
    backup_dir: Path | None = None  # where offhost-copy.json is (offhost/status.py); None: not shown
    offhost_max_age_h: float = 36.0
    metrics_hosts: frozenset[str] = frozenset()  # DDRA_METRICS_HOSTS: extra Host names for /metrics only
    watches_github: bool = False  # a repo is listed, so app/github_probe.py keeps the age of the last contact true
    gate_counts: GateCounts = field(default_factory=GateCounts)

    def github_contact_age_s(self) -> float | None:
        return GITHUB.age_s() if self.watches_github else None

    def drain_age_s(self, now: float) -> float | None:
        at = self.drainer.last_pass_at
        return None if at is None else max(0.0, now - at)

    def poll_age_s(self, now: float) -> float | None:
        at = None if self.poller is None else self.poller.last_pass_at
        return None if at is None else max(0.0, now - at)
