"""Load the API key for paid spike runs. The value is never printed or written anywhere."""

import os
from pathlib import Path

KEY_FILE = Path.home() / "Dev" / "pr-review-agent" / ".env"


def anthropic_api_key() -> str:
    if key := os.environ.get("ANTHROPIC_API_KEY"):
        return key
    for line in KEY_FILE.read_text().splitlines():
        name, _, value = line.partition("=")
        if name.strip() == "ANTHROPIC_API_KEY" and value.strip():
            return value.strip().strip('"').strip("'")
    raise RuntimeError(f"ANTHROPIC_API_KEY not found in the environment or {KEY_FILE}")
