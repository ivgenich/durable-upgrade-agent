"""`<NAME>_FILE`: read a secret from a file instead of the environment, for the compose stack's secrets.

For ANTHROPIC_API_KEY, DDRA_DATABASE_URL, DDRA_WEBHOOK_SECRET and DDRA_BACKUP_S3_SECRET_ACCESS_KEY, a
`<NAME>_FILE` path is read at start and its content (trimmed) put into this process's environment, before the
settings are read. A value set in an env file is part of the container's configuration, which `docker inspect`
shows to anyone with the Docker socket; a mounted file is not. Setting both `<NAME>` and `<NAME>_FILE` is
refused. An empty file counts as unset.
Called by ddra-serve, ddra-live, ddra-admin, ddra-alert and ddra-offhost before they read their settings.
"""

import os
from collections.abc import MutableMapping
from pathlib import Path

NAMES = ("ANTHROPIC_API_KEY", "DDRA_DATABASE_URL", "DDRA_WEBHOOK_SECRET", "DDRA_BACKUP_S3_SECRET_ACCESS_KEY")


class SecretFileError(RuntimeError):
    """A `_FILE` setting cannot be used. The message names the setting, never the value."""


def load(env: MutableMapping[str, str] | None = None) -> list[str]:
    """Fill each `<NAME>` from `<NAME>_FILE`. Returns the names filled."""
    env = os.environ if env is None else env
    filled: list[str] = []
    for name in NAMES:
        path = env.get(f"{name}_FILE", "").strip()
        if not path:
            continue
        if env.get(name, "").strip():
            raise SecretFileError(f"both {name} and {name}_FILE are set: keep one")
        try:
            value = Path(path).read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise SecretFileError(f"{name}_FILE: cannot read {path} ({type(exc).__name__})") from None
        if value:
            env[name] = value
            filled.append(name)
    return filled
