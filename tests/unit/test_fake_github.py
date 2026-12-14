"""The fake must answer like real GitHub did in the spike (tests/fixtures/github_responses, recorded in spike D.1)."""

import base64
import json
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from tests.fakes import FakeGitHub
from tests.fakes.webhooks import verify

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests/fixtures/github_responses"  # recorded from real GitHub in spike D.1
REPO, BRANCH = "acme/widget", "dependabot/npm_and_yarn/js-yaml-4.1.0"
MUTATION = """
mutation($input: CreateCommitOnBranchInput!) {
  createCommitOnBranch(input: $input) { commit { oid url committedDate } }
}"""


def fixture(name: str) -> Any:
    return json.loads((FIXTURES / f"{name}.json").read_text())


def commit_body(expected: str, op_key: str = "op-1", files: dict[str, str] | None = None) -> dict[str, Any]:
    adds = [
        {"path": p, "contents": base64.b64encode(c.encode()).decode()} for p, c in (files or {"a.txt": "x\n"}).items()
    ]
    return {
        "query": MUTATION,
        "variables": {
            "input": {
                "branch": {"repositoryNameWithOwner": REPO, "branchName": BRANCH},
                "message": {"headline": "fix: repair upgrade", "body": f"Ddra-Op: {op_key}"},
                "fileChanges": {"additions": adds},
                "expectedHeadOid": expected,
            }
        },
    }


@pytest.fixture
def gh() -> FakeGitHub:
    fake = FakeGitHub()
    fake.seed_pr(REPO, branch=BRANCH)
    return fake


def head(gh: FakeGitHub) -> str:
    return gh.repo(REPO).branches[BRANCH]


def test_spike_sequence_matches_fixtures(gh: FakeGitHub) -> None:
    client, start = gh.client(), head(gh)
    ok = client.post("/graphql", json=commit_body(start))
    assert ok.status_code == fixture("commit_ok")["status"]
    assert ok.json().keys() == fixture("commit_ok")["body"].keys()
    first = ok.json()["data"]["createCommitOnBranch"]["commit"]
    assert first.keys() == {"oid", "url", "committedDate"}

    retry = client.post("/graphql", json=commit_body(start))
    expected = fixture("commit_retry_same_request")["body"]
    expected["errors"][0]["message"] = expected["errors"][0]["message"].replace(
        "574f102c363590e6ffc089ac256480bc5f38e245", start
    )
    assert (retry.status_code, retry.json()) == (200, expected)

    unknown = client.post("/graphql", json=commit_body("0" * 40))
    assert (unknown.status_code, unknown.json()) == (200, fixture("commit_unknown_head")["body"])

    again = client.post("/graphql", json=commit_body(first["oid"])).json()["data"]["createCommitOnBranch"]
    assert again["commit"]["oid"] != first["oid"]  # identical content on the new head is a new (empty) commit
    assert [w.op_key for w in gh.journal.writes_of("commit")] == ["op-1", "op-1"]

    rest = client.get(f"/repos/{REPO}/commits/{first['oid']}").json()
    assert rest["commit"]["message"] == "fix: repair upgrade\n\nDdra-Op: op-1"
    assert [p["sha"] for p in rest["parents"]] == [start]
    assert {"sha", "commit", "parents", "files", "stats"} <= rest.keys() <= fixture("commit_rest")["body"].keys()


def test_dropped_response_applies_once_and_reconcile_finds_it(gh: FakeGitHub) -> None:
    gh.faults.drop_response_after_apply("graphql.createCommitOnBranch")
    client, start = gh.client(), head(gh)
    with pytest.raises(httpx.ReadTimeout):
        client.post("/graphql", json=commit_body(start))
    assert len(gh.journal.writes_of("commit", "op-1")) == 1
    retry = client.post("/graphql", json=commit_body(start)).json()
    assert retry["errors"][0]["type"] == "STALE_DATA"
    listed = client.get(f"/repos/{REPO}/commits", params={"sha": BRANCH, "per_page": 20}).json()
    found = [c["sha"] for c in listed if "Ddra-Op: op-1" in c["commit"]["message"]]
    assert found == [head(gh)]
    assert gh.journal.duplicates() == {}


def test_connect_error_variant_and_kth_match(gh: FakeGitHub) -> None:
    gh.faults.drop_response_after_apply("rest.create_comment", at_match=2, error="connect")
    client = gh.client()
    assert client.post(f"/repos/{REPO}/issues/1/comments", json={"body": "a"}).status_code == 201
    with pytest.raises(httpx.ConnectError):
        client.post(f"/repos/{REPO}/issues/1/comments", json={"body": "b\nDdra-Op: c-1"})
    assert client.post(f"/repos/{REPO}/issues/1/comments", json={"body": "c"}).status_code == 201
    assert [w.op_key for w in gh.journal.writes_of("comment")] == [None, "c-1", None]


def test_fail_before_apply_writes_nothing(gh: FakeGitHub) -> None:
    gh.faults.fail_before_apply("graphql.*", status=502)
    start = head(gh)
    assert gh.client().post("/graphql", json=commit_body(start)).status_code == 502
    assert head(gh) == start
    assert gh.journal.writes_of("commit") == []


@pytest.mark.parametrize("status", [403, 429])
def test_rate_limit_returns_retry_after(gh: FakeGitHub, status: int) -> None:
    gh.faults.rate_limit("rest.get_pull", status=status, retry_after=7)
    client = gh.client()
    limited = client.get(f"/repos/{REPO}/pulls/1")
    assert (limited.status_code, limited.headers["retry-after"]) == (status, "7")
    assert client.get(f"/repos/{REPO}/pulls/1").json()["head"]["sha"] == head(gh)


def test_external_push_makes_our_expected_head_stale(gh: FakeGitHub) -> None:
    start = head(gh)
    pushed = gh.push_external(BRANCH)
    assert gh.repo(REPO).pulls[1].head_sha == pushed.oid
    answer = gh.client().post("/graphql", json=commit_body(start)).json()
    assert answer["errors"][0]["type"] == "STALE_DATA"
    assert answer["data"] == {"createCommitOnBranch": None}


def test_rest_refs_and_unsupported_graphql(gh: FakeGitHub) -> None:
    client = gh.client()
    ref = client.get(f"/repos/{REPO}/git/ref/heads/{BRANCH}").json()
    assert ref["object"]["sha"] == head(gh)
    created = client.post(f"/repos/{REPO}/git/refs", json={"ref": "refs/heads/x", "sha": head(gh)})
    assert created.status_code == 201
    assert client.post(f"/repos/{REPO}/git/refs", json={"ref": "refs/heads/x", "sha": head(gh)}).status_code == 422
    assert client.get(f"/repos/{REPO}/git/ref/heads/missing").status_code == 404
    assert "errors" in client.post("/graphql", json={"query": "{ viewer { login } }"}).json()


def test_webhook_signature_verifies(gh: FakeGitHub) -> None:
    repo = gh.repo(REPO)
    delivery = gh.webhooks.pull_request(repo, repo.pulls[1], "synchronize", before="0" * 40)
    signature = delivery.headers["X-Hub-Signature-256"]
    assert verify("whsec", delivery.body, signature)
    assert not verify("whsec", delivery.body + b" ", signature)
    assert delivery.headers["X-GitHub-Event"] == "pull_request"
    assert delivery.payload()["after"] == head(gh)
    review = gh.add_review(1, "APPROVED")
    assert gh.webhooks.review_submitted(repo, repo.pulls[1], review).payload()["review"]["state"] == "approved"


@pytest.fixture
def served() -> Iterator[str]:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    proc = subprocess.Popen([sys.executable, "-m", "tests.fakes.serve", "--port", str(port)], cwd=ROOT)
    base = f"http://127.0.0.1:{port}"
    try:
        for _ in range(100):
            try:
                httpx.get(f"{base}/_fake/journal", timeout=0.5)
                break
            except httpx.TransportError:
                time.sleep(0.05)
        yield base
    finally:
        proc.terminate()
        proc.wait(timeout=10)


def test_out_of_process_commit_is_journaled(served: str) -> None:
    with httpx.Client(base_url=served, timeout=5) as client:
        seeded = client.post("/_fake/seed", json={"repo": REPO, "branch": BRANCH}).json()
        answer = client.post("/graphql", json=commit_body(seeded["head_sha"], op_key="oop-1")).json()
        oid = answer["data"]["createCommitOnBranch"]["commit"]["oid"]
        writes = client.get("/_fake/journal").json()["writes"]
    assert writes == [{"kind": "commit", "repo": REPO, "op_key": "oop-1", "oid": oid}]


def test_two_fakes_never_share_an_oid() -> None:
    # Docker resources are named after head shas; two test processes with equal fakes must not collide on them.
    from tests.fakes.github_state import GitHubState

    assert GitHubState().new_oid("same", "content") != GitHubState().new_oid("same", "content")
