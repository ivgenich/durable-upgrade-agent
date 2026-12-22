"""Which repositories ddra-live may run on: the same list and per-repo settings ddra-serve reads.

The list is DDRA_REPO_SETTINGS (the file) or DDRA_REPOS, read by core/repo_settings_file.py, the code ddra-serve
uses. With neither set, ddra-live refuses, as ddra-serve does: there is no flag to run without them. Listing one
repo is one line (DDRA_REPOS=owner/name), and running unlisted would skip that repo's approvers, caps and push
policy, which is the gap this closes.
"""

from ddra.core import repo_settings_file
from ddra.core.config import Settings
from ddra.core.repo_settings import RepoPolicy
from ddra.core.repo_settings_file import RepoSettingsError

NO_LIST = (
    "ddra-live: no repositories are listed. Set DDRA_REPOS=owner/name, or DDRA_REPO_SETTINGS to the settings file,"
    " as for ddra-serve (docs/SETTINGS.md)"
)


def load(settings: Settings) -> RepoPolicy:
    """The service's settings, read as ddra-serve reads them. A missing list or a bad file stops ddra-live here."""
    if not settings.repo_list and settings.repo_settings is None:
        raise SystemExit(NO_LIST)
    try:
        return repo_settings_file.from_settings(settings)
    except RepoSettingsError as exc:
        raise SystemExit(f"ddra-live: {exc}") from None


def refuse_own_app(policy: RepoPolicy, bot_login: str) -> None:
    try:
        repo_settings_file.refuse_own_app(policy, bot_login)
    except RepoSettingsError as exc:
        raise SystemExit(f"ddra-live: {exc}") from None


def refusal(policy: RepoPolicy | None, repo: str) -> str | None:
    """Why ddra-live will not run on this repo, or None. Checked before any GitHub call. No settings: refused."""
    if policy is None:  # live_runtime always sets one; kept so a future caller that forgets fails closed
        return NO_LIST.removeprefix("ddra-live: ")
    if policy.allows(repo):
        return None
    return f"{repo} is not listed in {policy.source}; list it there to run it (ddra-serve reads the same list)"
