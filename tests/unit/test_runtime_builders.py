"""The two Runtime builders hand the settings through: the API key to the model client, the push policy to the run."""

from pathlib import Path
from typing import Any

import pytest
from pydantic import SecretStr

from ddra.app import runtime_factory
from ddra.core import repo_settings_file
from ddra.core.config import Settings
from ddra.core.repo_settings import RepoPolicy
from ddra.live import run_pr
from ddra.sandbox import check_limits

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
        **({"repos": "acme/widget", "budget_usd_per_day": 5.0} | extra),  # type: ignore[arg-type]
    )


@pytest.fixture
def keys(monkeypatch: pytest.MonkeyPatch) -> list[str | None]:
    seen: list[str | None] = []

    def client(*, api_key: str | None = None, sdk_retries: int = 0) -> object:
        seen.append(api_key)
        return object()

    monkeypatch.setattr(runtime_factory, "make_client", client)
    monkeypatch.setattr(run_pr, "make_client", client)
    monkeypatch.setattr(runtime_factory, "app_access", lambda *a: (lambda _r: None, lambda _r: 7))
    monkeypatch.setattr("ddra.live.github_app.app_access", lambda *a: (lambda _r: None, lambda _r: 7))
    return seen


def test_the_service_runtime_uses_the_configured_key_and_policy(tmp_path: Path, keys: list[str | None]) -> None:
    rt = runtime_factory.build_runtime(_settings(tmp_path, push_policy="auto"))
    assert keys == [KEY]
    assert rt.push_policy == "auto"
    assert rt.bot_login == "ddra-app[bot]"
    assert rt.app_id == 1  # without it our own status check is read as CI


def test_the_live_runtime_uses_the_configured_key_and_policy(tmp_path: Path, keys: list[str | None]) -> None:
    rt = run_pr.live_runtime(_settings(tmp_path, push_policy="auto"), model="m", database_url="d", poll_s=5.0)
    assert keys == [KEY]
    assert rt.push_policy == "auto"
    assert rt.bot_login == "ddra-app[bot]"
    assert rt.app_id == 1
    assert rt.wait_poll_s == 5.0
    default = run_pr.live_runtime(_settings(tmp_path), model="m", database_url="d", poll_s=5.0)
    assert default.push_policy == "approve_first"


def test_the_live_runtime_applies_the_check_limits(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """ddra-live honours DDRA_CHECK_WORK_BYTES, DDRA_MAX_CONCURRENT_CHECKS and DDRA_MAX_CONCURRENT_INSTALLS as
    ddra-serve does."""
    seen: dict[str, int] = {}
    monkeypatch.setattr(check_limits, "configure", lambda **kw: seen.update(kw))
    settings = _settings(tmp_path, check_work_bytes=512 * 1024**2, max_concurrent_checks=2)
    run_pr.live_runtime(settings, model="claude-sonnet-5-5", database_url="postgresql://unused", poll_s=1.0)
    assert seen == {"work_bytes": 512 * 1024**2, "max_concurrent": 2, "max_installs": 4}


def test_the_service_runtime_carries_the_allowlist(tmp_path: Path, keys: list[str | None]) -> None:
    rt = runtime_factory.build_runtime(_settings(tmp_path, repos="acme/widget"))
    assert rt.repo_policy is not None
    assert rt.repo_policy.allows("acme/widget")
    assert not rt.repo_policy.allows("acme/other")


def test_the_service_runtime_takes_the_settings_read_at_start(
    tmp_path: Path, keys: list[str | None], monkeypatch: pytest.MonkeyPatch
) -> None:
    """app/main.py reads the settings file once and passes it on: the runtime does not read it again."""
    policy = RepoPolicy.from_repo_list(("acme/widget",), "approve_first")
    monkeypatch.setattr(repo_settings_file, "from_settings", lambda _s: pytest.fail("read twice"))
    assert runtime_factory.build_runtime(_settings(tmp_path), policy).repo_policy is policy
