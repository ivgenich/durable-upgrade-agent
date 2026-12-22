"""The Python searches: merged bot PRs that somebody else edited, by the comment the bot leaves then.

Each family is cut into merge windows (GitHub serves at most 1,000 hits per query), newest window at the start. The
search itself is the npm miner's PR_SEARCH; the changed files are read in batches, only for PRs whose shape passed
(asked for in the search, they made GitHub answer 502).
"""

import calendar
import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date

ROUNDS = {1: (date(2025, 1, 1), date(2026, 12, 21)), 2: (date(2023, 1, 1), date(2024, 12, 31))}
MAX_PAGES = 20  # of 50: GitHub's 1,000-hit limit
MAX_FILES = 50
_BASE = "is:pr is:merged is:public language:Python"
_EDITED = '"edited by someone other than Dependabot" in:comments'


@dataclass(frozen=True, slots=True)
class Family:
    name: str
    qualifiers: str
    months: float  # window size; 0.5 is half a month


FAMILIES = (
    Family("dependabot-uv", f"author:app/dependabot head:dependabot/uv {_EDITED}", 6),
    Family("dependabot-pip", f"author:app/dependabot head:dependabot/pip {_EDITED}", 3),
    Family(
        "renovate",
        'author:app/renovate "update dependency" in:title "does not recognize the last commit author" in:comments',
        0.5,
    ),
)

_NAME = re.compile(r"^[A-Za-z0-9_.-]+$")


def files_query(refs: list[tuple[str, int]]) -> str:
    """One GraphQL query reading the changed files of several PRs (aliases f0, f1, ...). Names are checked."""
    parts = []
    for i, (repo, number) in enumerate(refs):
        owner, name = repo.split("/", 1)
        if not (_NAME.fullmatch(owner) and _NAME.fullmatch(name)) or number <= 0:
            raise ValueError(f"bad PR reference {repo}#{number}")
        parts.append(
            f'f{i}: repository(owner: "{owner}", name: "{name}") {{ pullRequest(number: {number}) '
            f"{{ files(first: {MAX_FILES}) {{ totalCount nodes {{ path }} }} }} }}"
        )
    return "query {\n  " + "\n  ".join(parts) + "\n}\n"


def windows(start: date, end: date, months: float) -> Iterator[tuple[date, date]]:
    """[start, end] cut at calendar borders (months in half a month, or whole months counted from January),
    newest at the start."""
    cuts = []
    for year in range(start.year, end.year + 1):
        for month in range(1, 13):
            last = calendar.monthrange(year, month)[1]
            if months < 1:
                cuts += [
                    (date(year, month, 1), date(year, month, 15)),
                    (date(year, month, 16), date(year, month, last)),
                ]
            elif (month - 1) % int(months) == 0:
                to = month + int(months) - 1
                cuts.append((date(year, month, 1), date(year, to, calendar.monthrange(year, to)[1])))
    for a, b in reversed(cuts):
        if b >= start and a <= end:
            yield max(a, start), min(b, end)


def searches(round_no: int) -> Iterator[tuple[str, str]]:
    """(family name, query) for every search of a round, in the planned order."""
    start, end = ROUNDS[round_no]
    for family in FAMILIES:
        for a, b in windows(start, end, family.months):
            yield family.name, f"{_BASE} merged:{a}..{b} {family.qualifiers} sort:created-desc"
