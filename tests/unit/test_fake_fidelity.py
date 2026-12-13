"""Fake GitHub fidelity: every list route pages like GitHub, and a primary rate limit looks like GitHub's."""

import time

import httpx
import pytest

from tests.fakes import FakeGitHub

REPO = "acme/widget"


@pytest.fixture
def gh() -> FakeGitHub:
    fake = FakeGitHub()
    fake.seed_pr(REPO, number=1)
    return fake


def _pages(client: httpx.Client, path: str, key: str | None = None, per_page: int = 2) -> list[int]:
    sizes = []
    for page in (1, 2, 3):
        body = client.get(path, params={"per_page": per_page, "page": page}).json()
        sizes.append(len(body[key] if key else body))
    return sizes


def test_reviews_are_paged(gh: FakeGitHub) -> None:
    for _ in range(3):
        gh.add_review(1, "COMMENTED", repo=REPO)
    client = gh.client()
    assert _pages(client, f"/repos/{REPO}/pulls/1/reviews") == [2, 1, 0]
    assert len(client.get(f"/repos/{REPO}/pulls/1/reviews").json()) == 3  # default per_page is 30


def test_comments_are_paged(gh: FakeGitHub) -> None:
    for i in range(3):
        gh.add_comment(1, f"c{i}", user="maintainer", repo=REPO)
    assert _pages(gh.client(), f"/repos/{REPO}/issues/1/comments") == [2, 1, 0]


def test_check_runs_and_statuses_are_paged(gh: FakeGitHub) -> None:
    sha = gh.repo(REPO).pulls[1].head_sha
    for i in range(3):
        gh.add_check_run(sha, f"ci-{i}", repo=REPO)
        gh.set_status(sha, f"ctx-{i}", "success", repo=REPO)
    client = gh.client()
    assert _pages(client, f"/repos/{REPO}/commits/{sha}/check-runs", "check_runs") == [2, 1, 0]
    assert _pages(client, f"/repos/{REPO}/commits/{sha}/status", "statuses") == [2, 1, 0]
    assert client.get(f"/repos/{REPO}/commits/{sha}/status", params={"per_page": 1}).json()["total_count"] == 3


def test_per_page_is_capped_at_100(gh: FakeGitHub) -> None:
    for _ in range(101):
        gh.add_review(1, "COMMENTED", repo=REPO)
    assert len(gh.client().get(f"/repos/{REPO}/pulls/1/reviews", params={"per_page": 500}).json()) == 100


@pytest.mark.parametrize("status", [403, 429])
def test_primary_rate_limit_has_reset_but_no_retry_after(gh: FakeGitHub, status: int) -> None:
    gh.faults.primary_rate_limit("rest.get_pull", status=status, reset_in=42)
    client = gh.client()
    limited = client.get(f"/repos/{REPO}/pulls/1")
    assert limited.status_code == status
    assert "retry-after" not in limited.headers
    assert limited.headers["x-ratelimit-remaining"] == "0"
    assert abs(int(limited.headers["x-ratelimit-reset"]) - (int(time.time()) + 42)) <= 2
    assert "API rate limit exceeded" in limited.json()["message"]
    assert gh.journal.writes == []
    assert client.get(f"/repos/{REPO}/pulls/1").status_code == 200  # fired once


def test_primary_rate_limit_rejects_other_statuses(gh: FakeGitHub) -> None:
    with pytest.raises(ValueError, match="403 or 429"):
        gh.faults.primary_rate_limit("rest.get_pull", status=500)
