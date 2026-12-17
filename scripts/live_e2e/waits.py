"""The waits of a live scenario. Read-only: GitHub as the App, and the scenario's database. Each one retries an
unclear GitHub answer or a rate limit and prints a UTC-stamped line while it waits (scripts/live_bc/evidence.poll).
A wait that times out returns None; the caller decides."""

from typing import Any

from ddra.core.config import Settings
from ddra.github.observe import list_all
from ddra.storage.db import connect
from scripts.live_bc import reads
from scripts.live_bc.evidence import APPROVE, poll
from scripts.live_e2e import ours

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


def commits(cfg: Settings, repo: str, pr: int) -> list[dict[str, Any]]:
    return reads.commits(reads.client(cfg, repo), repo, pr)


def pr_head(cfg: Settings, repo: str, pr: int, wanted: str, timeout: float) -> str | None:
    """The PR's head once it is `wanted` (after the owner reset the branch), else None at the timeout."""
    gh = reads.client(cfg, repo)

    def step() -> str | None:
        now = str(reads.pull(gh, repo, pr)["head_sha"])
        return now if now == wanted else None

    return poll(step, timeout=timeout, interval=5, waiting=f"#{pr} not at {wanted[:12]} yet")


def is_open(cfg: Settings, repo: str, pr: int) -> bool:
    """One read: is the PR open now."""
    return str(reads.pull(reads.client(cfg, repo), repo, pr)["state"]) == "open"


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


def runs_now(database_url: str, repo: str, pr: int) -> bool:
    """Any run row for the PR in the scenario's database (a fresh one has none before the trigger)."""
    return bool(_runs(database_url, repo, pr))


def pr_state(cfg: Settings, repo: str, pr: int, wanted: str, timeout: float) -> str | None:
    """The PR's state once it is `wanted`; the last state read at the timeout."""
    gh = reads.client(cfg, repo)
    seen: list[str] = []

    def step() -> str | None:
        seen.append(str(reads.pull(gh, repo, pr)["state"]))
        return seen[-1] if seen[-1] == wanted else None

    return poll(step, timeout=timeout, interval=5, waiting=f"#{pr} not {wanted} yet") or (seen[-1] if seen else None)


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


def _ours(gh: Any, repo: str, pr: int, bot: str, instance: str) -> list[dict[str, Any]]:
    """This run instance's proposal comments, whole (the App's own text)."""
    raw = list(list_all(gh, f"/repos/{repo}/issues/{pr}/comments"))  # a generator: read twice below
    ids = {c["id"] for c in ours.proposals([ours.view(c) for c in raw], bot, instance)}
    return [c for c in raw if c["id"] in ids]


def approve_line(cfg: Settings, repo: str, pr: int, bot: str, instance: str, timeout: float) -> str | None:
    """The `/ddra approve <hash>` line of this run instance's proposal, still as posted (no outcome on top). An
    earlier scenario's proposal on the same PR has the same run id but another instance: it is never used."""
    gh = reads.client(cfg, repo)

    def step() -> str | None:
        found = [c for c in _ours(gh, repo, pr, bot, instance) if str(c["body"]).startswith(ours.OPENING)]
        if len(found) != 1:
            return None
        hit = APPROVE.search(str(found[0]["body"]))
        return hit.group(0) if hit else None

    return poll(step, timeout=timeout, interval=15, waiting=f"no proposal from instance {instance[:8]} yet")


def proposal_id(cfg: Settings, repo: str, pr: int, bot: str, instance: str, timeout: float) -> int | None:
    """The id of this run instance's one proposal comment (as posted or after its outcome edit)."""
    gh = reads.client(cfg, repo)

    def step() -> int | None:
        found = _ours(gh, repo, pr, bot, instance)
        return int(found[0]["id"]) if len(found) == 1 else None

    return poll(step, timeout=timeout, interval=15, waiting=f"no single proposal from instance {instance[:8]} yet")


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
