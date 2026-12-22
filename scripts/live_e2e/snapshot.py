"""One labelled capture of a scenario's state: GitHub as the App sees it, and the scenario's database. Read-only.

The GitHub part and most of the database part are scripts/live_bc/reads; dbreads adds the audit data and the
spend. Comment bodies are reduced to their opening line and the proposal marker they carry (ours.view); no token,
key or database URL is stored.
"""

from datetime import UTC, datetime
from typing import Any

from ddra.core.config import Settings
from ddra.github.observe import list_all
from scripts.live_bc import reads
from scripts.live_e2e import dbreads, ours

# The lane PRs collect comments over the scenarios; only the newest are kept in each capture (a proposal of this
# scenario is always among them: it is posted after the scenario's trigger). Keeps a capture well under the results
# guard's 16 KB per record (tests/unit/test_results_no_third_party.py).
COMMENTS_KEPT = 40


def kept(comments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return comments[-COMMENTS_KEPT:]


def capture(cfg: Settings, repo: str, pr: int, label: str) -> dict[str, Any]:
    gh = reads.client(cfg, repo)
    pull = reads.pull(gh, repo, pr)
    return {
        "label": label,
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
        "installation_permissions": reads.installation_permissions(cfg, repo),
        "pr": pull,
        "commits": reads.commits(gh, repo, pr),
        "comments": kept([ours.view(c) for c in list_all(gh, f"/repos/{repo}/issues/{pr}/comments")]),
        "checks_on_head": reads.check_conclusions(gh, repo, pull["head_sha"], cfg.github_app_id),
        "db": reads.database(cfg.database_url, repo, pr),
        "audit": dbreads.audit(cfg.database_url, repo, pr),
        "spend": dbreads.spend(cfg.database_url),
    }
