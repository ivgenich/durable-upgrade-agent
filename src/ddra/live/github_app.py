"""Which GitHub App ddra-live uses: the DDRA_GITHUB_* settings, the same ones ddra-serve reads.

`ddra-setup-app` writes them to ~/.config/ddra/ddra.env, which Settings reads. An older setup that only has
~/.config/ddra/app.json (id, slug) and app.pem still works as a fallback.
"""

import json
from collections.abc import Callable
from pathlib import Path

from ddra.app.runtime_factory import app_key
from ddra.core.config import CONFIG_DIR, Settings
from ddra.github.app_clients import app_access
from ddra.github.client import GitHubClient

Clients = Callable[[str], GitHubClient]
Accounts = Callable[[str], int | None]


def app_from(settings: Settings, config_dir: Path = CONFIG_DIR) -> tuple[Clients, Accounts, str]:
    """(repo -> client, repo -> the id of the account whose installation holds it, bot login), from one token mint, as
    ddra-serve has them (app/runtime_factory.py). Settings first; app.json + app.pem only when Settings names no App."""
    if settings.github_app_id is not None:
        if (settings.github_private_key_path is None and settings.github_private_key is None) or not (
            settings.github_app_slug
        ):
            raise SystemExit("set DDRA_GITHUB_PRIVATE_KEY_PATH and DDRA_GITHUB_APP_SLUG with DDRA_GITHUB_APP_ID")
        key = app_key(settings)
        if isinstance(key, Path) and not key.is_file():
            raise SystemExit(f"DDRA_GITHUB_PRIVATE_KEY_PATH: no file at {key}")
        bot = f"{settings.github_app_slug}[bot]"
        clients, accounts = app_access(settings.github_app_id, key, settings.github_api_url)
        return clients, accounts, bot
    legacy = config_dir / "app.json"
    if not legacy.is_file():
        raise SystemExit("no GitHub App configured: run ddra-setup-app, or set DDRA_GITHUB_APP_ID and friends")
    cfg = json.loads(legacy.read_text())
    clients, accounts = app_access(int(cfg["id"]), config_dir / "app.pem", settings.github_api_url)
    return clients, accounts, f"{cfg['slug']}[bot]"


def app_id_from(settings: Settings, config_dir: Path = CONFIG_DIR) -> int | None:
    """The id of the App `app_from` uses, or None when there is none."""
    if settings.github_app_id is not None:
        return settings.github_app_id
    legacy = config_dir / "app.json"
    return int(json.loads(legacy.read_text())["id"]) if legacy.is_file() else None
