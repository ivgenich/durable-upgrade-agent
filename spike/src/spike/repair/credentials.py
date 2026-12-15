"""Load the API key for paid spike runs, from the environment only. The value is never printed or written anywhere."""

import os


def anthropic_api_key() -> str:
    if key := os.environ.get("ANTHROPIC_API_KEY"):
        return key
    raise RuntimeError("set ANTHROPIC_API_KEY in the environment for a paid spike run")
