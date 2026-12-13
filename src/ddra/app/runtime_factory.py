"""The production Runtime from Settings: the GitHub App for repo access, the Anthropic model for repairs."""

from ddra.agent.anthropic_provider import AnthropicProvider, make_client
from ddra.core.config import Settings
from ddra.core.images import NODE_IMAGE
from ddra.core.paths import work_dir
from ddra.github.app_clients import repo_clients
from ddra.pricing import load_prices
from ddra.workflows.runtime import Runtime


def build_runtime(settings: Settings) -> Runtime:
    if settings.github_app_id is None or settings.github_private_key_path is None:
        raise RuntimeError("set DDRA_GITHUB_APP_ID and DDRA_GITHUB_PRIVATE_KEY_PATH to run the service")
    if not settings.github_app_slug:
        raise RuntimeError("set DDRA_GITHUB_APP_SLUG: the bot login is how the service recognises its own comments")
    for_repo = repo_clients(settings.github_app_id, settings.github_private_key_path, settings.github_api_url)
    return Runtime(
        provider=AnthropicProvider(make_client(), model=settings.model, effort=settings.effort),
        prices=load_prices(),
        database_url=settings.database_url,
        github=for_repo,
        work_dir=work_dir("runs"),
        image=NODE_IMAGE,
        push_policy=settings.push_policy,
        bot_login=f"{settings.github_app_slug}[bot]",
        budget_usd_per_run=settings.budget_usd_per_run,
        max_llm_calls=settings.max_llm_calls,
        max_tool_calls=settings.max_tool_calls,
    )
