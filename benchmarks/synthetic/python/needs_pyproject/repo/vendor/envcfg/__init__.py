"""envcfg 2.0.0

BREAKING: load() takes no `prefix`. The prefix comes from `[tool.envcfg] prefix = "..."` in the
pyproject.toml of the current directory, and environment names are matched case-sensitively.
"""

import os
import tomllib
from pathlib import Path

__version__ = "2.0.0"


def load(environ: dict[str, str] | None = None) -> dict[str, str]:
    env = os.environ if environ is None else environ
    path = Path("pyproject.toml")
    data = tomllib.loads(path.read_text()) if path.is_file() else {}
    prefix = data.get("tool", {}).get("envcfg", {}).get("prefix")
    if not prefix:
        raise LookupError("envcfg: set [tool.envcfg] prefix in pyproject.toml")
    return {k[len(prefix) :].lower(): v for k, v in env.items() if k.startswith(prefix)}
