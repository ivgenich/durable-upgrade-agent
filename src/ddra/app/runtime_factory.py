"""The production Runtime from Settings: the GitHub App for repo access, the Anthropic model for repairs."""

from pathlib import Path

from pydantic import SecretStr

from ddra.agent.anthropic_provider import AnthropicProvider, make_client
from ddra.core import repo_settings_file
from ddra.core.config import Settings, require_service
from ddra.core.images import NODE_IMAGE
from ddra.core.repo_settings import RepoPolicy
from ddra.github.app_clients import app_access
from ddra.pricing import load_prices
from ddra.workflows.runtime import Runtime


def app_key(settings: Settings) -> Path | SecretStr:
    """The App's private key: the PEM from the Keychain if it was read, else the key file."""
    if settings.github_private_key is not None:
        return settings.github_private_key
    assert settings.github_private_key_path is not None
    return settings.github_private_key_path.expanduser()


def build_runtime(settings: Settings, repo_policy: RepoPolicy | None = None) -> Runtime:
    """Fails with one error naming every missing setting (core.config.require_service). `repo_policy`: the settings
    the service read at start (app/main.py), so the file is read once; None reads them here."""
    require_service(settings)
    assert settings.github_app_id is not None
    assert settings.anthropic_api_key is not None
    for_repo, account_of = app_access(settings.github_app_id, app_key(settings), settings.github_api_url)
    client = make_client(api_key=settings.anthropic_api_key.get_secret_value())
    provider = AnthropicProvider(client, model=settings.model, effort=settings.effort, fallback=settings.model_fallback)
    return Runtime(
        provider=provider,
        prices=load_prices(),
        database_url=settings.database_url,
        github=for_repo,
        account_of=account_of,
        work_dir=settings.runs_dir,
        image=NODE_IMAGE,
        push_policy=settings.push_policy,
        auto_rule=settings.auto_rule,
        bot_login=f"{settings.github_app_slug}[bot]",
        app_id=settings.github_app_id,
        budget_usd_per_run=settings.budget_usd_per_run,
        budget_usd_per_day=settings.budget_usd_per_day,
        max_llm_calls=settings.max_llm_calls,
        max_tool_calls=settings.max_tool_calls,
        repo_policy=repo_policy or repo_settings_file.from_settings(settings),
    )
