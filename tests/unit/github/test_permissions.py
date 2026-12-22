"""can_write: only an answer that shows write access counts. A lookup GitHub refuses proves nothing."""

import pytest

from ddra.github.client import GitHubClient
from ddra.github.permissions import can_write
from tests.fakes import FakeGitHub

REPO = "acme/widget"


@pytest.fixture
def fake() -> FakeGitHub:
    fake = FakeGitHub()
    fake.seed_pr(REPO)
    fake.set_role("mona", "write")
    return fake


@pytest.mark.parametrize("status", [403, 404])
def test_a_refused_lookup_is_no_write_access(fake: FakeGitHub, status: int) -> None:
    gh = GitHubClient(fake.client())
    assert can_write(gh, REPO, "mona")
    fake.faults.fail_before_apply("rest.get_permission", status=status)
    assert not can_write(gh, REPO, "mona")


def test_an_answer_that_is_not_an_object_is_no_write_access() -> None:
    class _Gh:
        def get(self, _path: str) -> object:
            return ["write"]

    assert not can_write(_Gh(), REPO, "mona")  # type: ignore[arg-type]
