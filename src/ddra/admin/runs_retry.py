"""`ddra-admin runs retry`: give the PRs of runs that an outage or a daily cap ended a new run, as the service would.

It lists by default and changes nothing; --yes makes the runs. For each run it checks the service's rules
(admin/retry_check.py, admin/retry_caps.py), reads the PR from GitHub now, and makes a new waiting run for the PR's
current head (admin/retry_create.py). ddra-serve starts it in its turn, under its own settings.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ddra.admin import retry_caps, retry_check, retry_create, retry_reasons, retry_select
from ddra.admin.retry_reasons import CRASHED
from ddra.admin.retry_select import Candidate
from ddra.core.repo_settings import RepoPolicy
from ddra.storage import own_commits
from ddra.storage.db import Conn
from ddra.storage.spend_scope import Cap

ReadPull = Callable[[str, int], dict[str, Any]]  # (repo, pr) -> the REST pull object, read now
AccountOf = Callable[[str], int | None]  # repo -> the id of the account whose installation holds it


@dataclass(frozen=True)
class Service:
    """What the service runs with: the repo settings, its daily cap over all runs, GitHub, and the least one model
    call of a new run reserves under the caps (admin/retry_call_usd.py)."""

    policy: RepoPolicy
    daily_usd: float
    read_pull: ReadPull
    account_of: AccountOf
    call_usd: float


@dataclass(frozen=True)
class Line:
    run_id: str
    ended: str  # "FAILED docker_unavailable"
    new_run: str | None = None  # made (with --yes)
    head: str | None = None  # the head a new run is (or would be) for
    skip: str | None = None

    def text(self, apply: bool) -> str:
        if self.skip is not None:
            return f"skip   {self.run_id}  {self.ended}: {self.skip}"
        head = (self.head or "")[:12]
        crashed = " (CRASH LOOP, included by --include-crashed)" if self.ended.endswith(CRASHED) else ""
        if apply:
            return f"retry  {self.run_id}  {self.ended}{crashed}: new run {self.new_run} for head {head}, waiting"
        return f"retry  {self.run_id}  {self.ended}{crashed}: would make a new run for head {head}"


def run(
    conn: Conn,
    service: Service,
    *,
    since_s: float,
    repo: str | None = None,
    run_ids: list[str] | None = None,
    apply: bool = False,
    include_crashed: bool = False,
    emit: Callable[[Line], object] = lambda line: None,
) -> list[Line]:
    """`emit` gets each line as soon as it is made (a made run is already committed then)."""
    reasons = retry_reasons.allowed(include_crashed)
    found = retry_select.candidates(conn, since_s=since_s, reasons=reasons, repo=repo, run_ids=run_ids)
    conn.commit()
    batch: dict[Cap, float] = {}  # what the runs this call makes (or would make) reserve first, per cap
    lines: list[Line] = []
    for c in found:
        lines.append(_one(conn, service, c, _Pass(apply, reasons, batch)))
        emit(lines[-1])
    missing = [r for r in run_ids or [] if r not in {c.run_id for c in found}]
    for r in missing:
        lines.append(Line(r, "-", skip="no such run" + (f" in {repo}" if repo else "")))
        emit(lines[-1])
    return lines


@dataclass(frozen=True)
class _Pass:
    apply: bool
    reasons: frozenset[str]
    batch: dict[Cap, float]


def _one(conn: Conn, service: Service, c: Candidate, run: _Pass) -> Line:
    ended = f"{c.state.value} {c.reason or ''}".strip()
    if (why := retry_check.from_database(c, service.policy, run.reasons)) is not None:
        return Line(c.run_id, ended, skip=why)
    try:
        pull = service.read_pull(c.repo, c.pr_number)
        head, base = str(pull["head"]["sha"]), str(pull["base"]["sha"])
        account = service.account_of(c.repo)
    except Exception as exc:  # one PR GitHub cannot answer for must not stop the others
        return Line(c.run_id, ended, skip=f"could not read the PR from GitHub: {type(exc).__name__}")
    ours = own_commits.is_our_commit(conn, head)
    head_runs = retry_select.runs_for_head(conn, c.repo, c.pr_number, head)
    bots = service.policy.update_bots(c.repo)
    why = retry_check.from_pull(c, pull, our_commit=ours, head_runs=head_runs, bots=bots)
    if why is None and head != c.head_sha and head_runs > 0:  # force-pushed back to a head a person may have rejected
        why = "the PR's head moved to one that already had a run"
    scopes = retry_caps.caps(service.policy, service.daily_usd, c.repo, account)
    why = why or retry_caps.full(conn, scopes, service.call_usd, run.batch)
    conn.commit()
    if why is not None:
        return Line(c.run_id, ended, head=head, skip=why)
    if not run.apply:
        retry_caps.hold(run.batch, scopes, service.call_usd)  # a dry run counts what --yes would make
        return Line(c.run_id, ended, head=head)
    made = retry_create.make(conn, c, head_sha=head, base_sha=base)
    if made.run_id is None:
        return Line(c.run_id, ended, head=head, skip=made.why_not)
    retry_caps.hold(run.batch, scopes, service.call_usd)
    return Line(c.run_id, ended, new_run=made.run_id, head=head)
