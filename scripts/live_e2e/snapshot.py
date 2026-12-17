"""One labelled capture of a scenario's state: GitHub as the App sees it, and the scenario's database. Read-only.

The GitHub part and most of the database part are scripts/live_bc/reads; dbreads adds the audit data and the
spend. Comment bodies are reduced to their opening line; no token, key or database URL is stored.
"""

from datetime import UTC, datetime
from typing import Any

from ddra.core.config import Settings
from scripts.live_bc import reads
from scripts.live_e2e import dbreads


def capture(cfg: Settings, repo: str, pr: int, label: str) -> dict[str, Any]:
    gh = reads.client(cfg, repo)
    pull = reads.pull(gh, repo, pr)
    return {
        "label": label,
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
        "installation_permissions": reads.installation_permissions(cfg, repo),
        "pr": pull,
        "commits": reads.commits(gh, repo, pr),
        "comments": reads.comments(gh, repo, pr),
        "checks_on_head": reads.check_conclusions(gh, repo, pull["head_sha"]),
        "db": reads.database(cfg.database_url, repo, pr),
        "audit": dbreads.audit(cfg.database_url, repo, pr),
        "spend": dbreads.spend(cfg.database_url),
    }
