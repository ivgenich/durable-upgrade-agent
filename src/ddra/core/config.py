"""Service settings, read from the environment (prefix DDRA_). Secrets are paths or env vars, never defaults."""

from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

PushPolicy = Literal["approve_first", "auto"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="DDRA_", env_file=".env", extra="ignore", frozen=True)

    database_url: str = "postgresql://postgres:ddra@127.0.0.1:55432/ddra"
    github_api_url: str = "https://api.github.com"
    github_app_id: int | None = None
    github_private_key_path: Path | None = None
    github_app_slug: str | None = None  # the bot login is "<slug>[bot]"
    webhook_secret: str | None = Field(default=None, repr=False)

    push_policy: PushPolicy = "approve_first"
    model: str = "claude-sonnet-5-5"
    effort: Literal["low", "medium", "high"] = "medium"
    # Per-run limits, passed to the Runtime; each repair round records the values it started with.
    budget_usd_per_run: float = Field(default=2.0, gt=0)
    max_llm_calls: int = Field(default=25, gt=0)
    max_tool_calls: int = Field(default=60, gt=0)
