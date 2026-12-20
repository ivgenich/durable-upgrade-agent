"""What the poller must watch in a repo: the PRs with an active run, and the commits we pushed for them; and every
PR that has ever had a run, whose new heads are never too old to start one. The repo matches in any letter case."""

from dataclasses import dataclass
from datetime import datetime

from ddra.storage.db import Conn


@dataclass(frozen=True)
class Watched:
    run_id: str
    pr_number: int
    created_at: datetime
    our_commits: tuple[str, ...]  # result_sha of the run's ledger rows: where its CI runs


def active(conn: Conn, repo: str) -> list[Watched]:
    rows = conn.execute(
        "SELECT r.run_id, r.pr_number, r.created_at,"
        " coalesce(array_agg(a.result_sha ORDER BY a.created_at) FILTER (WHERE a.result_sha IS NOT NULL), '{}')"
        " FROM repair_runs r LEFT JOIN action_ledger a ON a.run_id = r.run_id"
        " WHERE lower(r.repo) = lower(%s) AND NOT r.terminal GROUP BY r.run_id ORDER BY r.pr_number",
        (repo,),
    ).fetchall()
    out: list[Watched] = []
    for run_id, number, created, shas in rows:
        assert isinstance(created, datetime)
        assert isinstance(number, int)
        assert isinstance(shas, list)
        out.append(Watched(str(run_id), number, created, tuple(str(s) for s in shas)))
    return out


def known_prs(conn: Conn, repo: str) -> frozenset[int]:
    """Every PR in the repo that has had a run, active or ended."""
    rows = conn.execute("SELECT DISTINCT pr_number FROM repair_runs WHERE lower(repo) = lower(%s)", (repo,)).fetchall()
    return frozenset(int(str(n)) for (n,) in rows)
