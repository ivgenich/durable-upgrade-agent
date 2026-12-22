"""The miner's rules, as pure functions over parsed GitHub data. Each returns the reason a PR is skipped, or "".

First pass (search data only): a merged bot PR, licence allowed, 2..MAX_COMMITS commits where the bot's commits come
first and every later commit is a human's (see anchor() for "update branch" merges), the bump's checks failed and the
final commit's checks passed.
"""

import re
from dataclasses import dataclass

from ddra.bench.real.mined.pr import BOT_LOGINS, PR_BOTS, Commit, PullRequest

ALLOWED_LICENSES = frozenset({"MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "ISC", "0BSD"})
MAX_COMMITS = 10
LANGUAGES = frozenset({"JavaScript", "TypeScript"})
FAILED = frozenset({"FAILURE", "ERROR"})
SHA256 = re.compile(r"^[0-9a-f]{64}$")  # a manifest stores SHA-1 ids only; a SHA-256 repository cannot be a case


def split(pr: PullRequest) -> tuple[tuple[Commit, ...], tuple[Commit, ...]]:
    """(leading bot commits, the rest)."""
    n = 0
    while n < len(pr.commits) and pr.commits[n].author in BOT_LOGINS:
        n += 1
    return pr.commits[:n], pr.commits[n:]


@dataclass(frozen=True, slots=True)
class Anchor:
    """The three commits a case is built from."""

    parent: str  # the base the bump applies to
    bump: Commit  # head: base + the bot's bump (what the agent gets)
    fix: Commit  # the PR's final commit: head + the human fix


def anchor(pr: PullRequest) -> Anchor | str:
    """The case's commits, or why the PR's commit list has no clean shape.

    Plain shape: bot commits, then human commits only. bump = last bot commit, parent = the first bot commit's parent.
    "Update branch" shape: bot commits, then one or more merges of the base branch (anyone may click the button),
    then human commits only. bump = the last merge: the bot's bump on the newer base; parent = that merge's parent
    from the base branch. The builder checks parent -> bump still changes only package.json files and the lockfile.
    """
    bot, rest = split(pr)
    if not bot:
        return "first commit is not the bot's"
    if any(len(c.parents) != 1 for c in bot):
        return "a merge commit among the bot's commits"
    merges = [i for i, c in enumerate(rest) if len(c.parents) != 1]
    last = merges[-1] if merges else -1
    if merges and merges != list(range(len(merges))):
        return "a human commit before a merge of the base branch"
    fixes = rest[last + 1 :]
    if not fixes:
        return "no human commit after the bot's"
    if odd := [c.sha[:10] for c in fixes if c.is_bot or not c.author]:
        return f"later commits by a bot or an unlinked author: {odd}"
    if any(SHA256.fullmatch(c.sha) for c in pr.commits):
        return "commit ids are not SHA-1 (a SHA-256 repository)"
    if not merges:
        return Anchor(bot[0].parents[0], bot[-1], fixes[-1])
    head = rest[last]
    branch_side = rest[last - 1].sha if last > 0 else bot[-1].sha
    if len(head.parents) != 2 or branch_side not in head.parents:
        return "a merge commit in the PR that is not a merge of the base branch into it"
    return Anchor(next(p for p in head.parents if p != branch_side), head, fixes[-1])


def first_pass(pr: PullRequest, *, checks: bool = True, languages: frozenset[str] = LANGUAGES) -> str:
    """Why `pr` is skipped on its search data ("" if it is not). checks=False stops before the check-state rules."""
    if pr.author not in PR_BOTS:
        return f"author {pr.author!r} is not a dependency bot"
    if not pr.merged_at:
        return "not merged"
    if pr.license not in ALLOWED_LICENSES:
        return f"licence {pr.license or 'none'} not allowed"
    if pr.is_fork or pr.is_archived:
        return "fork or archived repository"
    if pr.language not in languages:
        return f"primary language {pr.language or 'none'}"
    if not 2 <= pr.total_commits <= MAX_COMMITS or len(pr.commits) != pr.total_commits:
        return f"{pr.total_commits} commits"
    found = anchor(pr)
    if isinstance(found, str):
        return found
    return checks_problem(found) if checks else ""


def checks_problem(found: Anchor) -> str:
    """The check-state rules alone: the bump failed and the final commit passed, as far as GitHub recorded it."""
    if found.bump.checks not in FAILED and found.bump.checks != "":
        return f"bump commit checks {found.bump.checks}, not failed"
    if found.fix.checks not in ("SUCCESS", ""):
        return f"final commit checks {found.fix.checks}, not passed"
    return ""
