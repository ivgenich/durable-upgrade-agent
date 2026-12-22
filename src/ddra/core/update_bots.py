"""Which update bots the service works for: Dependabot and Renovate, plus the ones the operator lists for a repo.

The extra ones come only from the settings file on the host (`extra_update_bots`, core/repo_settings.py), never from
a file in a repository or a pull request. This module checks the entries; whether a pull request's author passes is
decided in one place, github/event_router.author_refusal, which also needs GitHub's user type to be `Bot`.

GitHub logins ignore case, so logins are compared in lower case. The `[bot]` suffix is GitHub's own spelling: people
cannot have `[` in a login, so a person's login can never be a valid entry.
"""

import re
from collections.abc import Callable, Iterable

DEFAULT_UPDATE_BOTS = frozenset({"dependabot[bot]", "renovate[bot]"})
SUFFIX = "[bot]"
_APP_SLUG = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,99}")

BotsFor = Callable[[str], frozenset[str]]  # owner/name -> the lower-case logins of the update bots taken there


def default_bots(repo: str) -> frozenset[str]:
    """No settings file: every repo has the same two bots."""
    del repo
    return DEFAULT_UPDATE_BOTS


def check_entries(logins: Iterable[str]) -> None:
    """Raise ValueError, naming the entry, for one that cannot be an extra update bot."""
    seen: set[str] = set()
    for login in logins:
        if why := _bad(login):
            raise ValueError(f"extra_update_bots: {login!r} {why}")
        if login.lower() in seen:
            raise ValueError(f"extra_update_bots: {login!r} is listed twice (GitHub names ignore case)")
        seen.add(login.lower())


def _bad(login: str) -> str | None:
    if not login.strip():
        return "is empty"
    if any(c.isspace() for c in login):
        return "has white space in it"
    if not login.endswith(SUFFIX):
        return "does not end in [bot]: only a GitHub App's bot login can be listed, never a person's"
    if not _APP_SLUG.fullmatch(login.removesuffix(SUFFIX)):
        return "is not a bot login: letters, digits, - and _ before [bot]"
    if login.lower() in DEFAULT_UPDATE_BOTS:
        return "is always taken: leave it out (the list adds to Dependabot and Renovate)"
    return None
