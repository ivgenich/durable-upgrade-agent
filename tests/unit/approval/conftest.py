import hashlib
from dataclasses import dataclass

import pytest

from ddra.approval.proposal import post_once, render
from ddra.core.diff import unified_diff
from ddra.github.client import GitHubClient
from tests.fakes import FakeGitHub

REPO, RUN = "acme/widget", "ddra:v1:acme/widget:1:abc"
BOT = "ddra-app[bot]"  # FakeGitHub's default author for our own writes
BASE = {"src/a.js": "const a = 1;\nmodule.exports = a;\n"}
CHANGES: dict[str, str | None] = {"src/a.js": "const a = 2;\nmodule.exports = a;\n"}
INSTANCE = "a1b2c3d4e5f60718"  # this run row's instance id (repair_runs.instance_id)
PATCH_SHA = hashlib.sha256(b"patch-1").hexdigest()
OLD_SHA = hashlib.sha256(b"patch-0").hexdigest()


@dataclass
class World:
    fake: FakeGitHub
    gh: GitHubClient
    head: str

    def propose(self, sha: str = PATCH_SHA, *, run: str = RUN, instance: str = INSTANCE) -> int:
        body = render(run, sha, unified_diff(BASE, CHANGES), instance=instance)
        return post_once(self.gh, REPO, 1, run, sha, body, author=BOT, instance=instance)


@pytest.fixture
def world() -> World:
    fake = FakeGitHub()
    pr = fake.seed_pr(REPO)
    fake.set_role("alice", "write")
    fake.set_role("mona", "maintain")
    fake.set_role("rita", "read")
    return World(fake, GitHubClient(fake.client()), pr.head_sha)
