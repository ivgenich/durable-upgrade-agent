"""Control routes that let an out-of-process test play the humans and read the PR as a human sees it.

GET  /_fake/pull?repo=&number=   head sha + comments
POST /_fake/act {"op": "comment" | "role" | "check_run" | "review", ...}
"""

from typing import Any

from tests.fakes.server import FakeGitHub


def pull(fake: FakeGitHub, query: dict[str, str]) -> tuple[int, Any]:
    repo = fake.repo(query.get("repo", "acme/widget"))
    number = int(query.get("number", "1"))
    pr = repo.pulls.get(number)
    if pr is None:
        return 404, {"message": "no such pull"}
    comments = [{"id": c.id, "user": c.user, "body": c.body} for c in repo.comments.get(number, [])]
    return 200, {"head": pr.head_sha, "comments": comments, "commits": len(repo.commits)}


def act(fake: FakeGitHub, body: dict[str, Any]) -> tuple[int, Any]:
    repo = str(body.get("repo", "acme/widget"))
    match body.get("op"):
        case "comment":
            c = fake.add_comment(int(body["number"]), str(body["body"]), user=str(body["user"]), repo=repo)
            return 201, {"id": c.id}
        case "role":
            fake.set_role(str(body["user"]), str(body["role"]), repo=repo)
            return 201, {}
        case "check_run":
            fake.add_check_run(
                str(body["sha"]),
                str(body.get("name", "ci")),
                conclusion=str(body.get("conclusion", "success")),
                repo=repo,
            )
            return 201, {}
        case "review":
            fake.add_review(
                int(body["number"]),
                str(body.get("state", "APPROVED")),
                repo=repo,
                user=str(body.get("user", "maintainer")),
            )
            return 201, {}
    return 422, {"message": f"unknown op {body.get('op')!r}"}
