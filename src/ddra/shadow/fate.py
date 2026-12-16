"""What happened to a shadow case's PR after discovery, from GitHub's public read API (GET only).

  open        the PR is still open                                   -> the case stays pending
  fixed       merged, with human commits after the frozen head       -> fix_sha: the PR's last commit
  not_fixed   anything else that ends the case, with its reason: merged as the bot left it, closed, superseded by a
              later Dependabot PR or fixed in a human PR that names the same package, rebased, base branch merged in

Only a fix on the frozen head can be graded the way docs/EVALUATION.md grades a mined case: the hidden tests are the
test files of the diff head -> fix. A fix on another head (a later bot PR, a human PR) is named, not graded.
Responses are untrusted data: parsed only.
"""

import re
from dataclasses import dataclass
from typing import Any, Literal, Protocol

from ddra.bench.real.mined.gh import NotFoundError

State = Literal["open", "fixed", "not_fixed"]
MAX_LATER_PRS = 100


class Reader(Protocol):
    """Read-only GitHub REST access (ddra.bench.real.mined.gh.Gh: GET only, back-off on rate limits)."""

    def rest(self, path: str) -> Any: ...


@dataclass(frozen=True, slots=True)
class Fate:
    state: State
    reason: str
    fix_sha: str = ""  # fixed only: the PR's last commit (the human fix, on the frozen head)
    ref: str = ""  # a link to the human fix (commit or PR), when one is known


def _login(user: Any) -> str:
    return str(user.get("login") or "") if isinstance(user, dict) else ""


def _is_bot(login: str) -> bool:
    return login.endswith("[bot]") or login in ("dependabot", "dependabot-preview", "renovate")


def _names_package(title: str, package: str) -> bool:
    return bool(re.search(rf"(?<![\w@/.-]){re.escape(package)}(?![\w/.-])", title, re.IGNORECASE))


def _later_fix(gh: Reader, repo: str, pr: int, package: str) -> Fate | None:
    """A later PR that names the same package: a bot PR supersedes this one; a merged human PR fixed it elsewhere."""
    listing = gh.rest(f"repos/{repo}/pulls?state=all&sort=created&direction=desc&per_page={MAX_LATER_PRS}")
    for other in listing if isinstance(listing, list) else []:
        number = int(other.get("number") or 0) if isinstance(other, dict) else 0
        if number <= pr or not _names_package(str(other.get("title") or ""), package):
            continue
        url = str(other.get("html_url") or f"https://github.com/{repo}/pull/{number}")
        if _is_bot(_login(other.get("user"))):
            return Fate("not_fixed", f"superseded by bot PR #{number}; any fix is on another head", ref=url)
        if other.get("merged_at"):
            return Fate("not_fixed", f"fixed in human PR #{number}, not on the frozen head", ref=url)
    return None


def _merged(gh: Reader, repo: str, pr: int, head_sha: str) -> Fate:
    commits = gh.rest(f"repos/{repo}/pulls/{pr}/commits?per_page=100")
    shas = [str(c.get("sha") or "") for c in commits] if isinstance(commits, list) else []
    if head_sha not in shas:
        return Fate("not_fixed", "the frozen head is no longer in the merged PR (rebased or force-pushed)")
    after = commits[shas.index(head_sha) + 1 :]
    if not after:
        return Fate("not_fixed", "merged as the bot left it: no commit after the frozen head")
    if any(len(c.get("parents") or []) > 1 for c in after):
        return Fate("not_fixed", "a merge commit after the frozen head (the fix diff would carry base-branch changes)")
    if any(_is_bot(_login(c.get("author"))) for c in after):
        return Fate("not_fixed", "a bot commit after the frozen head")
    fix = str(after[-1].get("sha") or "")
    return Fate("fixed", f"merged with {len(after)} human commit(s) after the frozen head", fix_sha=fix,
                ref=f"https://github.com/{repo}/commit/{fix}")  # fmt: skip


def lookup(gh: Reader, repo: str, pr: int, head_sha: str, package: str) -> Fate:
    """The PR's fate now. Raises GhError when GitHub cannot be read (the case then stays pending)."""
    try:
        pull = gh.rest(f"repos/{repo}/pulls/{pr}")
    except NotFoundError:
        return Fate("not_fixed", "the PR or its repository is gone (404)")
    if not isinstance(pull, dict):
        return Fate("not_fixed", "GitHub returned no pull request object")
    if pull.get("merged_at"):
        return _merged(gh, repo, pr, head_sha)
    if pull.get("state") == "open":
        return Fate("open", "still open")
    later = _later_fix(gh, repo, pr, package)
    return later or Fate("not_fixed", "closed without merge; no later PR names the package")
