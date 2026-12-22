import re
from pathlib import Path

from ddra.core.config import Settings
from ddra.live.setup_app import PERMISSIONS, manifest, settings_env


def test_manifest_asks_only_for_what_the_service_uses() -> None:
    m = manifest("ivgenich/ddra-scratch", 8765, "abc123")
    assert m["public"] is False
    assert m["redirect_url"] == "http://127.0.0.1:8765/cb"
    assert len(str(m["name"])) <= 34  # GitHub's App name limit
    assert PERMISSIONS["contents"] == "write"
    assert "administration" not in PERMISSIONS  # no settings, no branch protection, no merge-related admin
    assert "hook_attributes" not in m  # no webhook endpoint unless the operator adds one


def test_manifest_with_a_webhook_url_subscribes_the_routed_events() -> None:
    m = manifest("o/r", 8765, "abc123", "https://ddra.example/webhooks/github")
    assert m["hook_attributes"] == {"url": "https://ddra.example/webhooks/github", "active": True}
    assert m["default_events"] == [
        "check_run",
        "check_suite",
        "issue_comment",
        "pull_request",
        "pull_request_review",
        "workflow_run",
    ]


def test_settings_env_is_read_back_by_settings(tmp_path: Path) -> None:
    key = tmp_path / "app.pem"
    text = settings_env({"id": 42, "slug": "ddra-x", "webhook_secret": "whsec-1"}, key)
    env = tmp_path / "ddra.env"
    env.write_text(text)
    s = Settings(_env_file=env)  # type: ignore[call-arg]
    assert (s.github_app_id, s.github_app_slug, s.github_private_key_path) == (42, "ddra-x", key)
    assert s.webhook_secret is not None
    assert s.webhook_secret.get_secret_value() == "whsec-1"
    assert "whsec-1" not in repr(s)


WRITES = {"contents", "pull_requests"}  # the commit, and the comments on the PR (via the Pull requests permission)


def test_only_the_commit_and_the_pr_comments_need_write() -> None:
    """R1-07: issues stays read (the issue_comment webhook needs it), never write; no workflows permission."""
    assert {k for k, v in PERMISSIONS.items() if v == "write"} == WRITES
    assert PERMISSIONS["issues"] == "read"
    assert "workflows" not in PERMISSIONS


def test_every_github_write_the_service_makes_is_covered() -> None:
    """Every GitHub write in src/ddra goes to an endpoint the two write permissions cover. A grep of the source, so
    a new kind of write (a label, an issue edit) fails here until the manifest and this list are looked at again."""
    src = Path(__file__).resolve().parents[2] / "src" / "ddra"
    covered = {
        "/repos/{}/issues/{}/comments",  # a comment on the PR: Pull requests write
        "/repos/{}/issues/comments/{}",  # an edit of our comment: Pull requests write
        "/repos/{}/check-runs",  # the status check: Checks write, asked for only with --status-check
        "/repos/{}/check-runs/{}",
        "/graphql",  # createCommitOnBranch: Contents write
        "/app/installations/{}/access_tokens",  # the App's own token: no repository permission
    }
    call = re.compile(r"\bgh\.(?:post|patch|put|delete)(?:_with_headers)?\(\s*([^,)]+)")
    send = re.compile(r"_send\(\s*\"(?:POST|PATCH|PUT|DELETE)\",\s*([^,)]+)")
    found: set[str] = set()
    for f in src.rglob("*.py"):
        text = f.read_text()
        sends = [a for a in send.findall(text) if a.strip() != "path"]  # client.post/patch forward their path
        for arg in call.findall(text) + sends:
            arg = arg.strip()
            if arg == "path":  # outcome_steps builds the path one line above: read it there
                arg = re.findall(r"path = (f\"[^\"]+\")", text)[0]
            found.add(re.sub(r"\{[^}]*\}", "{}", arg.removeprefix("f").strip('"')))
    assert found <= covered, found - covered
    assert {"/repos/{}/issues/{}/comments", "/repos/{}/issues/comments/{}", "/graphql"} <= found


def test_the_status_check_permission_is_asked_for_only_with_the_flag(tmp_path: Path) -> None:
    assert manifest("o/r", 8765, "abc123")["default_permissions"] == PERMISSIONS
    assert PERMISSIONS["checks"] == "read"
    asked = manifest("o/r", 8765, "abc123", status_check=True)["default_permissions"]
    assert asked == PERMISSIONS | {"checks": "write"}
    app: dict[str, object] = {"id": 42, "slug": "ddra-x"}
    assert "DDRA_STATUS_CHECK" not in settings_env(app, tmp_path / "app.pem")
    assert "DDRA_STATUS_CHECK=true" in settings_env(app, tmp_path / "app.pem", status_check=True)
