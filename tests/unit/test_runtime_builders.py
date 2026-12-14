"""The two Runtime builders hand the settings through: the API key to the model client, the push policy to the run."""

from pathlib import Path
from typing import Any

import pytest
from pydantic import SecretStr

from ddra.app import runtime_factory
from ddra.core.config import Settings
from ddra.live import run_pr

KEY = "sk-test-not-a-real-key"


def _settings(tmp_path: Path, **extra: Any) -> Settings:
    pem = tmp_path / "app.pem"
    pem.write_text("not a key")
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        github_app_id=1,
        github_app_slug="ddra-app",
        github_private_key_path=pem,
        anthropic_api_key=SecretStr(KEY),
        webhook_secret=SecretStr("whsec"),
        database_url="postgresql://unused",
        work_dir=tmp_path,
        **extra,
    )


@pytest.fixture
def keys(monkeypatch: pytest.MonkeyPatch) -> list[str | None]:
    seen: list[str | None] = []

    def client(*, api_key: str | None = None, sdk_retries: int = 0) -> object:
        seen.append(api_key)
        return object()

    monkeypatch.setattr(runtime_factory, "make_client", client)
    monkeypatch.setattr(run_pr, "make_client", client)
    monkeypatch.setattr(runtime_factory, "repo_clients", lambda *a: lambda _r: None)
    monkeypatch.setattr("ddra.live.github_app.repo_clients", lambda *a: lambda _r: None)
    return seen


def test_the_service_runtime_uses_the_configured_key_and_policy(tmp_path: Path, keys: list[str | None]) -> None:
    rt = runtime_factory.build_runtime(_settings(tmp_path, push_policy="auto"))
    assert keys == [KEY]
    assert rt.push_policy == "auto"
    assert rt.bot_login == "ddra-app[bot]"


def test_the_live_runtime_uses_the_configured_key_and_policy(tmp_path: Path, keys: list[str | None]) -> None:
    rt = run_pr.live_runtime(_settings(tmp_path, push_policy="auto"), model="m", database_url="d", poll_s=5.0)
    assert keys == [KEY]
    assert rt.push_policy == "auto"
    assert rt.bot_login == "ddra-app[bot]"
    assert rt.wait_poll_s == 5.0
    default = run_pr.live_runtime(_settings(tmp_path), model="m", database_url="d", poll_s=5.0)
    assert default.push_policy == "approve_first"
