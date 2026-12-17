"""The waits of a live scenario. Read-only: GitHub as the App, and the scenario's database. Each one retries an
unclear GitHub answer or a rate limit and prints a UTC-stamped line while it waits (scripts/live_bc/evidence.poll).
A wait that times out returns None; the caller decides."""

from typing import Any

from ddra.core.config import Settings
from ddra.storage.db import connect
from scripts.live_bc import reads
from scripts.live_bc.evidence import APPROVE, poll
from scripts.live_e2e import facts

BOTS = frozenset({"dependabot[bot]"})
ENDED = frozenset({"NEEDS_HUMAN", "FAILED", "CANCELLED", "SUPERSEDED", "APPROVED_AWAITING_HUMAN_MERGE"})


def find_pr(cfg: Settings, repo: str, title_has: str, timeout: float) -> int | None:
    gh = reads.client(cfg, repo)

    def step() -> int | None:
        for p in gh.get(f"/repos/{repo}/pulls", state="open", per_page=100):
            if p["user"]["login"] in BOTS and title_has in p["title"]:
                return int(p["number"])
        return None

    return poll(step, timeout=timeout, interval=20, waiting=f"no open Dependabot PR with {title_has!r} yet")


def head(cfg: Settings, repo: str, pr: int) -> str:
    return str(reads.pull(reads.client(cfg, repo), repo, pr)["head_sha"])


def fresh_head(cfg: Settings, repo: str, pr: int, old: str, timeout: float) -> str | None:
    """Wait until Dependabot replaced the PR's head (`@dependabot recreate`): a new head, every commit its own."""
    gh = reads.client(cfg, repo)

    def step() -> str | None:
        now = str(reads.pull(gh, repo, pr)["head_sha"])
        if now == old:
            return None
        return now if all(c["author"] in BOTS for c in reads.commits(gh, repo, pr)) else None

    return poll(step, timeout=timeout, interval=15, waiting=f"#{pr} still on {old[:12]} (or not only Dependabot's)")


def _runs(database_url: str, repo: str, pr: int) -> list[dict[str, Any]]:
    return list(reads.database(database_url, repo, pr)["runs"])


def run_for_head(database_url: str, repo: str, pr: int, sha: str, timeout: float) -> dict[str, Any] | None:
    def step() -> dict[str, Any] | None:
        return next((r for r in _runs(database_url, repo, pr) if str(r["run_id"]).endswith(f":{sha}")), None)

    return poll(step, timeout=timeout, interval=10, waiting=f"no run for {sha[:12]} yet")


def run_state(database_url: str, run_id: str, wanted: frozenset[str], timeout: float) -> str | None:
    """The run's state once it is one of `wanted` or has ended; None at the timeout."""

    def step() -> str | None:
        with connect(database_url) as conn:
            row = conn.execute("SELECT state FROM repair_runs WHERE run_id = %s", (run_id,)).fetchone()
        state = str(row[0]) if row else None
        return state if state in wanted or state in ENDED else None

    return poll(step, timeout=timeout, interval=10, waiting=f"run not in {sorted(wanted)} yet")


def approve_line(cfg: Settings, repo: str, pr: int, bot: str, run_id: str, timeout: float) -> str | None:
    """The `/ddra approve <hash>` line of this run's proposal (its marker names the run)."""
    gh = reads.client(cfg, repo)

    def step() -> str | None:
        body = reads.proposal_body(gh, repo, pr, bot)
        if not body or f"run={run_id} " not in body.split("\n", 1)[0]:
            return None
        found = APPROVE.search(body)
        return found.group(0) if found else None

    return poll(step, timeout=timeout, interval=15, waiting=f"no proposal from the App for {run_id[-12:]} yet")


def proposal_id(cfg: Settings, repo: str, pr: int, bot: str, run_id: str, timeout: float) -> int | None:
    """The id of this run's proposal comment (as posted or after its outcome edit; facts.proposals)."""
    gh = reads.client(cfg, repo)

    def step() -> int | None:
        found = facts.proposals({"comments": reads.comments(gh, repo, pr)}, bot, run_id)
        return int(found[0]["id"]) if len(found) == 1 else None

    return poll(step, timeout=timeout, interval=15, waiting=f"no single proposal comment for {run_id[-12:]} yet")


def mergeable_state(cfg: Settings, repo: str, pr: int, wanted: str, timeout: float) -> str | None:
    gh = reads.client(cfg, repo)

    def step() -> str | None:
        state = reads.pull(gh, repo, pr).get("mergeable_state")
        return str(state) if state == wanted else None

    return poll(step, timeout=timeout, interval=10, waiting=f"#{pr} not {wanted} yet")


def comment_seen(database_url: str, comment_id: str, timeout: float) -> str | None:
    """Wait until the comment's webhook is in the inbox and processed; return when (the database's clock)."""

    def step() -> str | None:
        with connect(database_url) as conn:
            row = conn.execute(
                "SELECT processed_at FROM webhook_inbox WHERE payload #>> '{comment,id}' = %s"
                " AND processed_at IS NOT NULL",
                (comment_id,),
            ).fetchone()
        return str(row[0]) if row else None

    return poll(step, timeout=timeout, interval=5, waiting=f"comment {comment_id} not processed yet")


def ledger_status(database_url: str, run_id: str, status: str, timeout: float) -> str | None:
    def step() -> str | None:
        with connect(database_url) as conn:
            row = conn.execute(
                "SELECT status FROM action_ledger WHERE run_id = %s AND kind = 'COMMIT' ORDER BY created_at DESC",
                (run_id,),
            ).fetchone()
        return str(row[0]) if row and row[0] == status else None

    return poll(step, timeout=timeout, interval=10, waiting=f"commit ledger not {status} yet")
