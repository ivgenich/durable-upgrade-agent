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
