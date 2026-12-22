"""Which commits carry the check, and what each one says.

Before our push: the head the run started from. After it: our commit, and the old head's check is closed with a
pointer. A PR shows only its head's checks, so a check left on the old head would not be seen there.
"""

from collections.abc import Callable
from dataclasses import dataclass

from ddra.core.states import TERMINAL
from ddra.status_check import view
from ddra.status_check.records import DueRun
from ddra.status_check.view import View

Allowed = Callable[[str], bool]


@dataclass(frozen=True)
class Target:
    sha: str
    view: View
    create: bool  # False: bring an existing check up to date, never make one


def web_base(api_url: str) -> str:
    """The web address that belongs to the API's: github.com, or the host of a GitHub Enterprise Server."""
    trimmed = api_url.rstrip("/")
    return "https://github.com" if trimmed == "https://api.github.com" else trimmed.removesuffix("/api/v3")


def targets(run: DueRun, web: str, *, proposal: int | None, listed: bool) -> list[Target]:
    """In the order to write them: the old head is closed before the new one is touched."""
    pr_url = f"{web}/{run.repo}/pull/{run.pr_number}"
    link = None if proposal is None else f"{pr_url}#issuecomment-{proposal}"
    now = view.of_state(run.state, run.reason, pr_url, link)
    if not listed and run.state not in TERMINAL:
        now = view.unlisted(pr_url)  # nobody can approve there any more: do not hold the PR for the approval wait
    # GitHub shows the newest check of a name: one made now for an ended run would hide the newer run's.
    create = listed and not (run.state in TERMINAL and run.newer_run)
    if run.our_commit is None:
        return [Target(run.initial_head, now, create)]
    return [Target(run.initial_head, view.moved(pr_url), False), Target(run.our_commit, now, create)]
