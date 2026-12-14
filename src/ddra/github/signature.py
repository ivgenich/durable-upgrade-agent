"""Webhook signature check (X-Hub-Signature-256: sha256=<hex HMAC of the raw body>)."""

import hashlib
import hmac


def valid_signature(secret: str, body: bytes, header: str | None) -> bool:
    if not header or not header.startswith("sha256="):
        return False
    expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest().encode()
    # Bytes, not str: compare_digest raises TypeError on a non-ASCII str, which would answer 500 instead of 401.
    given = header.removeprefix("sha256=").encode("utf-8", errors="surrogateescape")
    return hmac.compare_digest(expected, given)
