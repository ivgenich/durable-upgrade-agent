"""Secrets out of any text the matrix writes to its evidence or prints: error messages, stop reasons, cleanup
notes.

An exception from psycopg or httpx can quote a connection URL, and a URL can carry a password. `scrub` removes
the values it is given (the database base URL, the Anthropic key) and the user:password part of any URL.
"""

import os
import re

_CREDENTIALS = re.compile(r"([A-Za-z][A-Za-z0-9+.-]*://)[^\s/@]+@")
REDACTED = "<redacted>"


def secrets(api_key: str | None = None) -> list[str]:
    """The secret values this process may hold: the database base URL and the Anthropic key."""
    found = [os.environ.get("DDRA_DATABASE_URL_BASE", "").rstrip("/"), os.environ.get("ANTHROPIC_API_KEY", "")]
    return [s for s in [*found, api_key or ""] if len(s) >= 8]


def scrub(text: str, values: list[str] | None = None) -> str:
    """`text` with each secret value and each URL's user:password replaced by <redacted>."""
    for value in sorted(values if values is not None else secrets(), key=len, reverse=True):
        text = text.replace(value, REDACTED)
    return _CREDENTIALS.sub(rf"\1{REDACTED}@", text)
