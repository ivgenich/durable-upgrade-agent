"""Dependabot and Renovate PRs for pip and uv start runs like npm ones: the router keys on the author, not on the
branch name, and the preflight reads the bump from the changed lock (uv.lock or requirements), never the title."""

import pytest

from ddra.github.event_router import route


@pytest.mark.parametrize(
    ("author", "branch"),
    [
        ("dependabot[bot]", "dependabot/pip/httpx-0.28.1"),
        ("dependabot[bot]", "dependabot/uv/httpx-0.28.1"),
        ("renovate[bot]", "renovate/httpx-0.x"),
    ],
)
def test_python_update_prs_start_a_run(author: str, branch: str) -> None:
    payload = {
        "action": "opened",
        "repository": {"full_name": "acme/app"},
        "pull_request": {
            "number": 7,
            "user": {"login": author, "type": "Bot" if author.endswith("[bot]") else "User"},
            "head": {"sha": "a" * 40, "ref": branch, "repo": {"full_name": "acme/app"}},
        },
    }
    assert route("pull_request", payload).action == "start_run"
