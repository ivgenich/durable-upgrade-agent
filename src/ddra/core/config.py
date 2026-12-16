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
AutoRule = Literal["off", "pristine_canary"]
Ingest = Literal["webhook", "poll"]
SecretSource = Literal["env", "keychain"]
SandboxRuntime = Literal["runc", "runsc"]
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
    # Off by default, and not turned on anywhere: the stronger rule `auto` would need (pristine test files plus a
    # harness canary, verification/auto_rule.py). Only with DDRA_PUSH_POLICY=auto too. It awaits more adversarial
    # review and the owner's decision (docs/THREAT_MODEL.md, "The auto rule (off)").
    auto_rule: AutoRule = "off"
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

    # --- Running on one Mac (docs/OPERATIONS.md) ---
    # webhook: GitHub posts to /webhooks/github (the hosted case). poll: the service lists DDRA_REPOS itself every
    # DDRA_POLL_S seconds and needs no public endpoint (app/poller.py).
    ingest: Ingest = "webhook"
    repos: str = ""  # comma list of owner/name, read in poll mode, and in webhook mode for the catch-up below
    # Webhook mode: every this many seconds (and once at start), list DDRA_REPOS as poll mode does, so a
    # run-starting delivery that was lost (service, tunnel or database down) still starts its run. 0: off. Needs
    # DDRA_REPOS; without it there is no catch-up (app/main.py logs it at start).
    webhook_catch_up_s: float = Field(default=900.0, ge=0)
    poll_s: float = Field(default=180.0, ge=10)
    # Poll mode never starts a run on a bump PR opened more than this many hours ago, nor before the service first
    # ran against this database (app/poller.py). A PR that already has a run is still followed.
    poll_start_max_age_h: float = Field(default=72.0, gt=0)
    # How long a sandbox call waits for Docker Desktop after `open -a Docker` (sandbox/docker_host.py).
    docker_start_s: float = Field(default=120.0, gt=0)
    # runc: Docker's default. runsc: gVisor for the check containers; Docker must have it registered.
    sandbox_runtime: SandboxRuntime = "runc"
    # Set: ddra-serve refuses to start unless DDRA_SANDBOX_RUNTIME is this and Docker has it registered
    # (sandbox/runtime_check.py). The Linux setup sets runsc (docs/LINUX.md).
    require_sandbox_runtime: SandboxRuntime | None = None
    # env: secrets from the environment and env files. keychain: from the macOS Keychain (core/keychain.py).
    secrets: SecretSource = "env"
    # The App private key itself (PEM). Only filled from the Keychain; DDRA_GITHUB_PRIVATE_KEY_PATH is the file form.
    github_private_key: SecretStr | None = None

    @property
    def repo_list(self) -> tuple[str, ...]:
        """DDRA_REPOS as a tuple, blanks and repeats dropped, order kept."""
        names = (r.strip() for r in self.repos.split(","))
        return tuple(dict.fromkeys(r for r in names if r))

    @field_validator("repos")
    @classmethod
    def _repos_are_owner_name(cls, value: str) -> str:
        for name in (r.strip() for r in value.split(",")):
            if name and (name.count("/") != 1 or name.startswith("/") or name.endswith("/")):
                raise ValueError(f"DDRA_REPOS entries must be owner/name, not {name!r}")
        return value

    @field_validator("webhook_catch_up_s")
    @classmethod
    def _catch_up_is_off_or_slow(cls, value: float) -> float:
        if 0 < value < 60:
            raise ValueError("DDRA_WEBHOOK_CATCH_UP_S must be 0 (off) or at least 60 seconds")
        return value

    @field_validator(
        "github_private_key_path",
        "github_app_slug",
        "webhook_secret",
        "anthropic_api_key",
        "github_private_key",
        mode="before",
    )
    @classmethod
    def _blank_is_unset(cls, value: object) -> object:
        """A blank value passed in code (not only from env) is unset too: '' must never become Path('.')."""
        return None if isinstance(value, str) and not value.strip() else value


def missing_for_service(settings: Settings) -> list[str]:
    """What the webhook service cannot run without, as setting names. Empty: ready."""
    key_set = settings.github_private_key_path or settings.github_private_key
    needed: list[tuple[str, object]] = [
        ("DDRA_GITHUB_APP_ID", settings.github_app_id),
        ("DDRA_GITHUB_PRIVATE_KEY_PATH", key_set),
        ("DDRA_GITHUB_APP_SLUG", settings.github_app_slug),
        ("ANTHROPIC_API_KEY", settings.anthropic_api_key),
    ]
    if settings.ingest == "webhook":  # poll mode has no endpoint, so nothing to sign
        needed.insert(3, ("DDRA_WEBHOOK_SECRET", settings.webhook_secret))
    else:
        needed.append(("DDRA_REPOS", settings.repo_list or None))
    missing = [name for name, value in needed if value is None]
    key = settings.github_private_key_path
    if settings.github_private_key is None and key is not None and not key.is_file():
        missing.append(f"DDRA_GITHUB_PRIVATE_KEY_PATH (no file at {key})")
    return missing


def require_service(settings: Settings) -> None:
    """Raise one clear error naming every missing setting. Called at service start, never at import."""
    if missing := missing_for_service(settings):
        raise RuntimeError(
            "missing settings: " + ", ".join(missing) + ". Set them in the environment, in .env, or run "
            "ddra-setup-app (it writes ~/.config/ddra/ddra.env). See README 'Running it'."
        )
