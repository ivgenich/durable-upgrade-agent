"""RA-05: a 200 answer of the wrong JSON shape while reading the decision is an unclear answer (retried within the
existing caps), like a 200 that is not JSON, not a bug that ends the run FAILED or a stale proposal."""

import json
from typing import Any

import httpx
import pytest

from ddra.approval.decision import find_decision
from ddra.github.client import GitHubClient
from ddra.github.errors import UnclearResponseError

REPO, HEAD, SHA = "acme/widget", "h" * 40, "f" * 64
GOOD_PULL = {"head": {"sha": HEAD}, "state": "open"}
PROPOSAL = {"id": 5, "body": f"<!-- ddra:proposal run=r sha={SHA} -->", "created_at": "2026-12-13T12:00:00Z",
            "user": {"login": "ddra-app[bot]", "type": "Bot"}}  # fmt: skip


def _client(pull: Any, comments: Any) -> GitHubClient:
    def handler(request: httpx.Request) -> httpx.Response:
        body = pull if request.url.path.endswith("/pulls/1") else comments
        return httpx.Response(200, content=json.dumps(body).encode(), headers={"content-type": "application/json"})

    return GitHubClient(httpx.Client(transport=httpx.MockTransport(handler)), api_url="https://api.github.test")


def _decide(gh: GitHubClient) -> str:
    return find_decision(gh, REPO, 1, proposal_comment_id=5, patch_sha256=SHA, expected_head=HEAD).kind


@pytest.mark.parametrize("pull", [[], None, "ok", {"state": "open"}, {"head": None}, {"head": {"sha": 7}}])
def test_a_pull_of_the_wrong_shape_is_unclear(pull: Any) -> None:
    with pytest.raises(UnclearResponseError):
        _decide(_client(pull, [PROPOSAL]))


@pytest.mark.parametrize("comments", [{}, None, "ok", [None], [PROPOSAL, 3], [{"body": "x"}], [{"id": "x"}],
     [PROPOSAL, {"id": 6, "body": f"/ddra approve {SHA[:12]}", "user": "alice"}],
     [PROPOSAL, {"id": 6, "body": f"/ddra approve {SHA[:12]}", "user": 7}]])  # fmt: skip
def test_comments_of_the_wrong_shape_are_unclear(comments: Any) -> None:
    with pytest.raises(UnclearResponseError):
        _decide(_client(GOOD_PULL, comments))


def test_the_right_shape_still_decides() -> None:
    assert _decide(_client(GOOD_PULL, [PROPOSAL])) == "pending"
