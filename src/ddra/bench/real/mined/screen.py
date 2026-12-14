"""The miner's rules, as pure functions over parsed GitHub data. Each returns the reason a PR is skipped, or "".

First pass (search data only): a merged bot PR, licence allowed, 2..MAX_COMMITS commits where the bot's commits come
first and every later commit is a human's, no merge commits, the last bot commit's checks failed and the final
commit's checks passed.
"""

from ddra.bench.real.mined.pr import BOT_LOGINS, PR_BOTS, Commit, PullRequest

ALLOWED_LICENSES = frozenset({"MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "ISC", "0BSD"})
MAX_COMMITS = 10
LANGUAGES = frozenset({"JavaScript", "TypeScript"})
FAILED = frozenset({"FAILURE", "ERROR"})


def split(pr: PullRequest) -> tuple[tuple[Commit, ...], tuple[Commit, ...]]:
    """(leading bot commits, the rest)."""
    n = 0
    while n < len(pr.commits) and pr.commits[n].author in BOT_LOGINS:
        n += 1
    return pr.commits[:n], pr.commits[n:]


def first_pass(pr: PullRequest, *, checks: bool = True) -> str:
    """Why `pr` is skipped on its search data ("" if it is not). checks=False stops before the check-state rules."""
    if pr.author not in PR_BOTS:
        return f"author {pr.author!r} is not a dependency bot"
    if not pr.merged_at:
        return "not merged"
    if pr.license not in ALLOWED_LICENSES:
        return f"licence {pr.license or 'none'} not allowed"
    if pr.is_fork or pr.is_archived:
        return "fork or archived repository"
    if pr.language not in LANGUAGES:
        return f"primary language {pr.language or 'none'}"
    if not 2 <= pr.total_commits <= MAX_COMMITS or len(pr.commits) != pr.total_commits:
        return f"{pr.total_commits} commits"
    bot, human = split(pr)
    if not bot:
        return "first commit is not the bot's"
    if not human:
        return "no human commit after the bot's"
    if odd := [c.sha[:10] for c in human if c.is_bot or not c.author]:
        return f"later commits by a bot or an unlinked author: {odd}"
    if any(len(c.parents) != 1 for c in pr.commits):
        return "a merge commit in the PR"
    if not checks:
        return ""
    if bot[-1].checks not in FAILED and bot[-1].checks != "":
        return f"bump commit checks {bot[-1].checks}, not failed"
    if human[-1].checks not in ("SUCCESS", ""):
        return f"final commit checks {human[-1].checks}, not passed"
    return ""
