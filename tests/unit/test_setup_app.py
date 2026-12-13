from ddra.live.setup_app import PERMISSIONS, manifest


def test_manifest_asks_only_for_what_the_service_uses() -> None:
    m = manifest("ivgenich/ddra-scratch", 8765, "abc123")
    assert m["public"] is False
    assert m["redirect_url"] == "http://127.0.0.1:8765/cb"
    assert len(str(m["name"])) <= 34  # GitHub's App name limit
    assert PERMISSIONS["contents"] == "write"
    assert "administration" not in PERMISSIONS  # no settings, no branch protection, no merge-related admin
    assert "hook_attributes" not in m  # no webhook endpoint unless the operator adds one
