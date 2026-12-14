"""Where the Mac setup keeps its files. Functions, not constants: nothing is read or created at import."""

from pathlib import Path

import ddra


def home() -> Path:
    return Path.home()


def state_dir(base: Path | None = None) -> Path:
    """The service's working directory under launchd (its `.cache` work dir lives here)."""
    return (base or home()) / "Library" / "Application Support" / "ddra"


def backups_dir(base: Path | None = None) -> Path:
    return state_dir(base) / "backups"


def log_dir(base: Path | None = None) -> Path:
    return (base or home()) / "Library" / "Logs" / "ddra"


def launch_agents_dir(base: Path | None = None) -> Path:
    return (base or home()) / "Library" / "LaunchAgents"


def templates_dir() -> Path:
    """deploy/macos in the checkout `ddra-mac` runs from (uv installs the project editable)."""
    return Path(ddra.__file__).resolve().parents[2] / "deploy" / "macos"
