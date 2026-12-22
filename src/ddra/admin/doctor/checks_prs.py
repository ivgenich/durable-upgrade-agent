"""Open bump PRs: which of the repo's open PRs the service would take (github/event_router.refusal: an update bot's
PR whose head branch is in the repo itself), which bots' PRs it ignores (doctor/pr_authors.py), and in poll mode
which are too old to start a run (app/poller.py)."""

from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg

from ddra.admin.doctor import pr_authors
from ddra.admin.doctor.facts import Facts
from ddra.admin.doctor.result import Line, ok, warn
from ddra.github import poll_events
from ddra.github.errors import GitHubError
from ddra.github.event_router import FORK, refusal
from ddra.storage import heartbeat, poll_targets

NO_PAST_RUNS = " (past runs not read from the database)"


def _too_old(f: Facts, pulls: list[dict[str, Any]], now: datetime) -> list[int]:
    """Bump PRs poll mode starts no run for: opened before the cut-off and never had a run."""
    cutoff = now - timedelta(hours=f.settings.poll_start_max_age_h)
    known: frozenset[int] = frozenset()  # without the database: no PR counts as having had a run
    if f.db is not None and not f.schema_note:
        try:
            first = heartbeat.first_started(f.db)
            known = poll_targets.known_prs(f.db, f.name)
            f.db.rollback()
            cutoff = cutoff if first is None else max(cutoff, first)
        except psycopg.Error:
            f.db.rollback()
    bots = pr_authors.update_bots(f)
    events = poll_events.from_open_pulls(f.name, pulls, bots=bots, not_before=cutoff, watched=known)
    fresh = {e.payload["number"] for e in events}
    return sorted(int(p["number"]) for p in pulls if p.get("number") not in fresh)


def bump_prs(f: Facts, now: datetime | None = None) -> Line:
    if f.repository is None:
        return warn("bump_prs", "not checked: the repo could not be read", "fix the lines above")
    try:
        pulls = f.reader.open_pulls(f.name)
    except GitHubError as exc:
        return warn("bump_prs", f"not read from GitHub: {exc}", "run doctor again")
    bots = pr_authors.update_bots(f)
    ours, others = pr_authors.split(pulls, bots)
    forks = [int(p["number"]) for p in ours if refusal(f.name, p, bots) == FORK]
    taken = [p for p in ours if refusal(f.name, p, bots) is None]
    ignored, fix = pr_authors.ignored(others, bots)
    also = f"; {ignored}" if ignored else ""
    if not taken:
        why = f"no open PR by {' or '.join(sorted(bots))} to repair ({len(others)} other open PR(s) are never taken)"
        if forks:
            why += f"; bot PR(s) from a fork, never taken: {forks}"
        return warn("bump_prs", why + also, fix or "nothing to do: a run starts when a bot opens or updates a PR")
    numbers = [int(p["number"]) for p in taken]
    if f.settings.ingest == "poll":
        old = _too_old(f, taken, now or datetime.now(UTC))
        if old:
            return warn(
                "bump_prs",
                f"open bump PRs {numbers}; poll mode starts no run for {old}: opened more than"
                f" {f.settings.poll_start_max_age_h:g} h ago, or before the service started on this database,"
                " and never run" + ("" if f.db is not None and not f.schema_note else NO_PAST_RUNS) + also,
                "start one by hand with ddra-live (docs/RUNBOOK.md)",
            )
    return ok("bump_prs", f"open bump PRs the service would take: {numbers}{also}")
