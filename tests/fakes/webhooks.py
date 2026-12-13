"""Signed webhook deliveries (X-Hub-Signature-256 = HMAC-SHA256 of the raw body)."""

import hashlib
import hmac
import json
import random
import uuid
from dataclasses import dataclass
from typing import Any

from tests.fakes.github_state import IssueComment, PullRequest, Repo, Review
from tests.fakes.wire import user


@dataclass(frozen=True)
class Delivery:
    event: str
    delivery_id: str
    headers: dict[str, str]
    body: bytes

    def payload(self) -> Any:
        return json.loads(self.body)


def sign(secret: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def verify(secret: str, body: bytes, signature: str) -> bool:
    return hmac.compare_digest(sign(secret, body), signature)


class WebhookFactory:
    def __init__(self, secret: str, *, installation_id: int = 1, seed: int = 0) -> None:
        self.secret = secret
        self.installation_id = installation_id
        self._rng = random.Random(seed)  # noqa: S311 - deterministic delivery ids

    def _deliver(self, event: str, repo: Repo, payload: dict[str, Any]) -> Delivery:
        payload |= {
            "repository": {"full_name": repo.full_name, "name": repo.name, "owner": user(repo.owner)},
            "installation": {"id": self.installation_id},
            "sender": payload.pop("sender", user("dependabot[bot]")),
        }
        body = json.dumps(payload, separators=(",", ":")).encode()
        delivery_id = str(uuid.UUID(int=self._rng.getrandbits(128), version=4))
        headers = {
            "Content-Type": "application/json",
            "User-Agent": "GitHub-Hookshot/fake",
            "X-GitHub-Event": event,
            "X-GitHub-Delivery": delivery_id,
            "X-GitHub-Hook-Installation-Target-Type": "integration",
            "X-Hub-Signature-256": sign(self.secret, body),
        }
        return Delivery(event, delivery_id, headers, body)

    @staticmethod
    def _pr(repo: Repo, pr: PullRequest) -> dict[str, Any]:
        return {
            "number": pr.number,
            "state": "open",
            "user": user(pr.author),
            "head": {"ref": pr.head_ref, "sha": pr.head_sha, "repo": {"full_name": repo.full_name}},
            "base": {"ref": pr.base_ref, "sha": repo.branches.get(pr.base_ref), "repo": {"full_name": repo.full_name}},
        }

    def pull_request(self, repo: Repo, pr: PullRequest, action: str, *, before: str | None = None) -> Delivery:
        """action: "opened" or "synchronize" (pass `before` = the previous head for synchronize)."""
        payload: dict[str, Any] = {"action": action, "number": pr.number, "pull_request": self._pr(repo, pr)}
        if action == "synchronize":
            payload |= {"before": before, "after": pr.head_sha}
        return self._deliver("pull_request", repo, payload)

    def review_submitted(self, repo: Repo, pr: PullRequest, review: Review) -> Delivery:
        body = {"id": review.id, "state": review.state.lower(), "body": review.body, "user": user(review.user)}
        payload = {
            "action": "submitted",
            "review": body | {"commit_id": review.commit_id, "submitted_at": review.submitted_at},
            "pull_request": self._pr(repo, pr),
            "sender": user(review.user),
        }
        return self._deliver("pull_request_review", repo, payload)

    def check_suite_completed(self, repo: Repo, pr: PullRequest, conclusion: str, *, suite_id: int = 1) -> Delivery:
        suite = {
            "id": suite_id,
            "head_branch": pr.head_ref,
            "head_sha": pr.head_sha,
            "status": "completed",
            "conclusion": conclusion,
            "pull_requests": [{"number": pr.number, "head": {"ref": pr.head_ref, "sha": pr.head_sha}}],
        }
        return self._deliver("check_suite", repo, {"action": "completed", "check_suite": suite})

    def issue_comment_created(self, repo: Repo, pr: PullRequest, comment: IssueComment) -> Delivery:
        issue = {
            "number": pr.number,
            "pull_request": {"url": f"https://api.github.com/repos/{repo.full_name}/pulls/{pr.number}"},
        }
        body = {"id": comment.id, "body": comment.body, "user": user(comment.user), "created_at": comment.created_at}
        payload = {"action": "created", "issue": issue, "comment": body, "sender": user(comment.user)}
        return self._deliver("issue_comment", repo, payload)
