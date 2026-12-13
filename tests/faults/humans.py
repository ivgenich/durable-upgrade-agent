"""A scripted maintainer for the out-of-process fake: approves the proposal, turns CI green, approves the review.

Each step acts once, based only on what the fake shows, so the driver can run in any process and resume.
"""

import re
from dataclasses import dataclass, field

import httpx

REPO = "acme/widget"
PROPOSAL = re.compile(r"ddra:proposal run=\S+ sha=([0-9a-f]{64})")


@dataclass
class Maintainer:
    url: str
    number: int
    done: set[str] = field(default_factory=set)

    def _act(self, **body: object) -> None:
        httpx.post(f"{self.url}/_fake/act", json={"repo": REPO, **body}, timeout=5).raise_for_status()

    def pull(self) -> dict[str, object]:
        r = httpx.get(f"{self.url}/_fake/pull", params={"repo": REPO, "number": self.number}, timeout=5)
        r.raise_for_status()
        return dict(r.json())

    def step(self, initial_head: str) -> None:
        pr = self.pull()
        comments = pr["comments"]
        assert isinstance(comments, list)
        sha = next((m.group(1) for c in comments if (m := PROPOSAL.search(c["body"]))), None)
        if sha and "approve" not in self.done:
            self._act(op="comment", number=self.number, user="maintainer", body=f"/ddra approve {sha[:16]}")
            self.done.add("approve")
        head = str(pr["head"])
        if head != initial_head and "ci" not in self.done:
            self._act(op="check_run", sha=head, name="ci", conclusion="success")
            self._act(op="review", number=self.number, state="APPROVED", user="maintainer")
            self.done.add("ci")
