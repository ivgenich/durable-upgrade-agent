"""Service settings, read from the environment (prefix DDRA_), then `.env`, then ~/.config/ddra/ddra.env.

A blank value (`DDRA_MODEL=` in a copied `.env.example`) counts as unset, so the default applies. Reading the
settings never fails for a missing secret: `missing_for_service()` names what the service needs, and the service
checks it when it starts, not when a module is imported. Secrets are paths or env vars, never defaults, and the
API key and webhook secret are `SecretStr`, so they never show in a repr or a log line.
"""

from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PushPolicy = Literal["approve_first", "auto"]
# Written by `ddra-setup-app` (App id, slug, key path, webhook secret); `.env` and the environment override it.
CONFIG_DIR = Path.home() / ".config" / "ddra"
SETUP_ENV_FILE = CONFIG_DIR / "ddra.env"


class Settings(BaseSettings):
    # pydantic-settings: later env files win, real environment variables win over all of them.
    model_config = SettingsConfigDict(
        env_prefix="DDRA_",
        env_file=(SETUP_ENV_FILE, ".env"),
        env_ignore_empty=True,
        extra="ignore",
        frozen=True,
    )

    database_url: str = "postgresql://postgres:ddra@127.0.0.1:55432/ddra"
    github_api_url: str = "https://api.github.com"
    github_app_id: int | None = None
    github_private_key_path: Path | None = None
    github_app_slug: str | None = None  # the bot login is "<slug>[bot]"
    webhook_secret: SecretStr | None = None
    anthropic_api_key: SecretStr | None = Field(
        default=None, validation_alias=AliasChoices("ANTHROPIC_API_KEY", "DDRA_ANTHROPIC_API_KEY")
    )

    push_policy: PushPolicy = "approve_first"
    model: str = "claude-sonnet-5-5"
    effort: Literal["low", "medium", "high"] = "medium"
    # Per-run limits, passed to the Runtime; each repair round records the values it started with.
    budget_usd_per_run: float = Field(default=2.0, gt=0)
    max_llm_calls: int = Field(default=25, gt=0)
    max_tool_calls: int = Field(default=60, gt=0)
    # Spend of all runs together over the last 24 hours, from usage_records. None: no such cap.
    budget_usd_per_day: float | None = Field(default=None, gt=0)
    work_dir: Path = Path(".cache")  # snapshots and run folders; never inside site-packages
    # Each check's work area is a tmpfs (memory): size it for the largest node_modules (sandbox.check_limits).
    check_work_bytes: int = Field(default=2 * 1024**3, ge=256 * 1024**2)
    max_concurrent_checks: int = Field(default=1, gt=0)

    @field_validator("github_private_key_path", "github_app_slug", "webhook_secret", "anthropic_api_key", mode="before")
    @classmethod
    def _blank_is_unset(cls, value: object) -> object:
        """A blank value passed in code (not only from env) is unset too: '' must never become Path('.')."""
        return None if isinstance(value, str) and not value.strip() else value


def missing_for_service(settings: Settings) -> list[str]:
    """What the webhook service cannot run without, as setting names. Empty: ready."""
    missing = [
        name
        for name, value in (
            ("DDRA_GITHUB_APP_ID", settings.github_app_id),
            ("DDRA_GITHUB_PRIVATE_KEY_PATH", settings.github_private_key_path),
            ("DDRA_GITHUB_APP_SLUG", settings.github_app_slug),
            ("DDRA_WEBHOOK_SECRET", settings.webhook_secret),
            ("ANTHROPIC_API_KEY", settings.anthropic_api_key),
        )
        if value is None
    ]
    key = settings.github_private_key_path
    if key is not None and not key.is_file():
        missing.append(f"DDRA_GITHUB_PRIVATE_KEY_PATH (no file at {key})")
    return missing


def require_service(settings: Settings) -> None:
    """Raise one clear error naming every missing setting. Called at service start, never at import."""
    if missing := missing_for_service(settings):
        raise RuntimeError(
            "missing settings: " + ", ".join(missing) + ". Set them in the environment, in .env, or run "
            "ddra-setup-app (it writes ~/.config/ddra/ddra.env). See README 'Running it'."
        )
