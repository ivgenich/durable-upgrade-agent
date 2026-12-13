"""The demo App's local config: ~/.config/ddra/app.json (id, slug) and app.pem (read only to sign)."""

import json
from collections.abc import Callable
from pathlib import Path

from ddra.github.app_clients import repo_clients
from ddra.github.client import GitHubClient

CONFIG_DIR = Path.home() / ".config" / "ddra"


def load_app() -> tuple[int, str]:
    """(app id, bot login)."""
    cfg = json.loads((CONFIG_DIR / "app.json").read_text())
    return int(cfg["id"]), f"{cfg['slug']}[bot]"


def clients(app_id: int) -> Callable[[str], GitHubClient]:
    return repo_clients(app_id, CONFIG_DIR / "app.pem")
