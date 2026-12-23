"""Service settings, read from the environment (prefix DDRA_), then `.env`, then ~/.config/ddra/ddra.env.

With DDRA_ENV_FILES=none (set by the Linux units, deploy/linux/systemd) only the environment counts: the unit's
EnvironmentFile lines in /etc/ddra. The service's own user owns its working folder and home, so a `.env` or
`~/.config/ddra/ddra.env` there could otherwise add settings /etc leaves out, such as DDRA_REPO_SETTINGS_SELF_OWNED.
Unset, both files are read, as before.

A blank value (`DDRA_MODEL=` in a copied `.env.example`) counts as unset, so the default applies. Reading the
settings never fails for a missing secret: `missing_for_service()` names what the service needs, and the service
checks it when it starts, not when a module is imported. Secrets are paths or env vars, never defaults, and the
API key and webhook secret are `SecretStr`, so they never show in a repr or a log line.
"""

import os
from collections.abc import Mapping
from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from ddra.core import host_names

PushPolicy = Literal["approve_first", "auto"]
AutoRule = Literal["off", "pristine_canary"]
Ingest = Literal["webhook", "poll"]
SecretSource = Literal["env", "keychain"]
SandboxRuntime = Literal["runc", "runsc"]
# The default active-run limit per check slot. From the burst test (docs/RESULTS-burst-1.md): with 10 runs on one
# slot every proposal came within 24 s; half that leaves room. A starting point, not a measured best.
ACTIVE_RUNS_PER_CHECK = 5
# Written by `ddra-setup-app` (App id, slug, key path, webhook secret); `.env` and the environment override it.
CONFIG_DIR = Path.home() / ".config" / "ddra"
SETUP_ENV_FILE = CONFIG_DIR / "ddra.env"


def env_files(environ: Mapping[str, str] = os.environ) -> tuple[Path | str, ...]:
    """The env files read after the environment: none with DDRA_ENV_FILES=none, else the two above. An explicit
    marker, not systemd's INVOCATION_ID, which every child of any systemd service inherits."""
    return () if environ.get("DDRA_ENV_FILES") == "none" else (SETUP_ENV_FILE, ".env")


class Settings(BaseSettings):
    # pydantic-settings: later env files win, real environment variables win over all of them.
    model_config = SettingsConfigDict(
        env_prefix="DDRA_",
        env_file=env_files(),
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
    # Show each run's state as a check run on its PR (status_check/). Off: no GitHub call is made for it. On: the App
    # needs the permission `checks: write`, which each installation must accept (docs/OPERATIONS.md, "Status check").
    status_check: bool = False
    # The Ed25519 private key that signs a record of each approved push (attest/). Unset: no record is made. A file only
    # its owner may read, made by `ddra-admin attest keygen` (docs/ATTESTATION.md).
    attest_key_path: Path | None = None
    model: str = "claude-sonnet-5-5"
    effort: Literal["low", "medium", "high"] = "medium"
    # The API's server-side refusal fallback, a beta: another Anthropic model may answer a call the model declines. Off:
    # neither the beta nor the `fallbacks` field is sent, and a call reserves one attempt (agent/anthropic_provider.py).
    model_fallback: bool = True
    # Per-run limits, passed to the Runtime; each repair round records the values it started with.
    budget_usd_per_run: float = Field(default=2.0, gt=0)
    max_llm_calls: int = Field(default=25, gt=0)
    max_tool_calls: int = Field(default=60, gt=0)
    # Spend of all runs together over the last 24 hours, from usage_records. ddra-serve refuses to start without it
    # (missing_for_service); None is left for tests, benchmarks and ddra-live.
    budget_usd_per_day: float | None = Field(default=None, gt=0)
    work_dir: Path = Path(".cache")  # snapshots and run folders; never inside site-packages
    # Each check's work area is a tmpfs (memory): size it for the largest node_modules (sandbox.check_limits).
    check_work_bytes: int = Field(default=2 * 1024**3, ge=256 * 1024**2)
    max_concurrent_checks: int = Field(default=1, gt=0)
    # Egress sessions (an install's network and proxy) at once (sandbox/check_limits.py). Docker's default address
    # pools give about 30 networks in all, shared with everything else on the host.
    max_concurrent_installs: int = Field(default=4, gt=0)
    # PR runs doing work (before their proposal) at once; the rest wait in the inbox's order (storage/admission.py).
    # Unset: ACTIVE_RUNS_PER_CHECK for each check slot. A run waiting for approval, CI or a review does not count.
    max_active_runs: int | None = Field(default=None, gt=0)
    # The alert jobs send an alert when the oldest run waiting for a place under that limit has waited this long:
    # the service is not starting runs, or the limit is too low for the load (mac/alerts.py).
    alert_waiting_h: float = Field(default=6.0, gt=0)
    # ddra-alert sends an alert when the service had no contact with GitHub for this long (alert/github_contact.py). The
    # least is 1.5 h: the service asks after 15 minutes without contact, and a rate limit can hold it back for an hour.
    alert_github_h: float = Field(default=2.0, ge=1.5)

    # --- Running on one Mac (docs/OPERATIONS.md) ---
    # webhook: GitHub posts to /webhooks/github (the hosted case). poll: the service lists the allowed repos itself
    # every DDRA_POLL_S seconds and needs no public endpoint (app/poller.py).
    ingest: Ingest = "webhook"
    repos: str = ""  # comma list of owner/name: the allowlist when there is no DDRA_REPO_SETTINGS file
    # The per-repository settings file (TOML, core/repo_settings_file.py): the allowlist, push policy and daily
    # budgets per repository and per GitHub account. Set this or DDRA_REPOS, not both. A repo not listed is ignored.
    repo_settings: Path | None = None
    # Who besides root may own that file (a user name or uid). The service's own user is refused unless
    # DDRA_REPO_SETTINGS_SELF_OWNED=true, the documented override for one Mac (docs/SETTINGS.md).
    repo_settings_owner: str | None = None
    repo_settings_self_owned: bool = False
    # Webhook mode: every this many seconds (and once at start), list the allowed repos as poll mode does, so a
    # run-starting delivery that was lost (service, tunnel or database down) still starts its run. 0: off.
    webhook_catch_up_s: float = Field(default=900.0, ge=0)
    poll_s: float = Field(default=180.0, ge=10)
    # Poll mode never starts a run on a bump PR opened more than this many hours ago, nor before the service first
    # ran against this database (app/poller.py). A PR that already has a run is still followed.
    poll_start_max_age_h: float = Field(default=72.0, gt=0)
    # Comma list of exact Host names that may read GET /metrics besides the loopback names (app/host_check.py): the
    # name a Prometheus server uses for this service. No wildcards. Blank: loopback only.
    metrics_hosts: str = ""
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

    # --- Off-host backup copies (src/ddra/offhost/, docs/OPERATIONS.md "Off-host backup copies"). Off when
    # backup_copy_to is blank. Each backup is encrypted with the key file, copied, read back and compared.
    backup_copy_to: str | None = None  # s3://bucket/prefix, or a destination your copy command understands
    backup_copy_command: str | None = None  # `SOURCE DESTINATION` tool, run without a shell (offhost/command.py)
    backup_copy_key_file: Path | None = None  # 64 hex characters, mode 0600; keep a second copy off the host
    backup_s3_endpoint: str | None = None  # blank: https://s3.<region>.amazonaws.com
    backup_s3_region: str = "us-east-1"
    backup_s3_access_key_id: str | None = None
    backup_s3_secret_access_key: SecretStr | None = None
    backup_copy_max_age_h: float = Field(default=36.0, gt=0)  # older last good copy: an alert

    @property
    def runs_dir(self) -> Path:
        """Where ddra-serve keeps its run folders: the workflows make them, the drainer's reaper removes them."""
        return self.work_dir.expanduser() / "runs"

    @property
    def active_runs_limit(self) -> int:
        """DDRA_MAX_ACTIVE_RUNS, or ACTIVE_RUNS_PER_CHECK per check slot when it is unset."""
        return self.max_active_runs or ACTIVE_RUNS_PER_CHECK * self.max_concurrent_checks

    @property
    def repo_list(self) -> tuple[str, ...]:
        """DDRA_REPOS as a tuple, blanks and repeats dropped, order kept. GitHub names ignore case, so a repeat in
        another case (`acme/widget,Acme/Widget`) is a repeat too: the first spelling is kept, and the repo is
        polled once."""
        names = (r.strip() for r in self.repos.split(","))
        first: dict[str, str] = {}
        for name in names:
            if name:
                first.setdefault(name.lower(), name)
        return tuple(first.values())

    @property
    def metrics_host_names(self) -> frozenset[str]:
        return host_names.exact_names(self.metrics_hosts, "DDRA_METRICS_HOSTS")

    @field_validator("metrics_hosts")
    @classmethod
    def _metrics_hosts_are_exact_names(cls, value: str) -> str:
        host_names.exact_names(value, "DDRA_METRICS_HOSTS")
        return value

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
        "attest_key_path",
        "repo_settings",
        "repo_settings_owner",
        "backup_copy_to",
        "backup_copy_command",
        "backup_copy_key_file",
        "backup_s3_endpoint",
        "backup_s3_access_key_id",
        "backup_s3_secret_access_key",
        mode="before",
    )
    @classmethod
    def _blank_is_unset(cls, value: object) -> object:
        """A blank value passed in code (not only from env) is unset too: '' must never become Path('.')."""
        return None if isinstance(value, str) and not value.strip() else value


class MissingSettingsError(RuntimeError):
    """The service cannot start: the message names every setting it still needs."""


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
    # The allowlist, in both modes: a repo not listed is ignored, so with none the service would do nothing.
    needed.append(("DDRA_REPOS or DDRA_REPO_SETTINGS", settings.repo_list or settings.repo_settings))
    # A daily cap over all runs, always: there is no default amount, so the operator states one.
    needed.append(("DDRA_BUDGET_USD_PER_DAY", settings.budget_usd_per_day))
    missing = [name for name, value in needed if value is None]
    key = settings.github_private_key_path
    if settings.github_private_key is None and key is not None and not key.is_file():
        missing.append(f"DDRA_GITHUB_PRIVATE_KEY_PATH (no file at {key})")
    return missing


def require_service(settings: Settings) -> None:
    """Raise one clear error naming every missing setting. Called at service start, never at import."""
    if missing := missing_for_service(settings):
        raise MissingSettingsError(
            "missing settings: " + ", ".join(missing) + ". Set them in the environment, or in .env or "
            "~/.config/ddra/ddra.env (not read with DDRA_ENV_FILES=none). ddra-setup-app writes the App's settings to "
            "~/.config/ddra/ddra.env; ANTHROPIC_API_KEY, the repo list and DDRA_BUDGET_USD_PER_DAY are yours to "
            "add. See README 'Running it'."
        )
