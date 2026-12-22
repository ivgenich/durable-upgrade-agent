"""The npm miner's GitHub reader with a hard request budget that holds across runs.

Every network attempt (retries too) adds a line to a ledger file before it is sent; at the limit, no more are sent.
Pages of the search are GraphQL, so the pause between requests is the short one.
"""

import time
from pathlib import Path

from ddra.bench.real.mined.gh import Gh


class BudgetSpentError(RuntimeError):
    """The request budget is used up. Not a GhError, so the miner stops instead of moving to the next PR."""


class BudgetGh(Gh):
    def __init__(self, cache: Path, ledger: Path, limit: int, *, offline: bool = False) -> None:
        super().__init__(cache, offline=offline)
        self.ledger = ledger
        self.limit = limit
        self.used = len(ledger.read_text(encoding="utf-8").splitlines()) if ledger.is_file() else 0

    def _pace(self, argv: list[str]) -> None:
        if self.used >= self.limit:
            raise BudgetSpentError(f"{self.used} of {self.limit} GitHub requests used")
        super()._pace(argv)
        self.used += 1
        self.ledger.parent.mkdir(parents=True, exist_ok=True)
        what = "graphql" if "graphql" in argv else argv[-1].split("?", 1)[0]
        with self.ledger.open("a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())} {what}\n")
