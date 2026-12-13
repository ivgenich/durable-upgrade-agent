"""Webhook signature check (X-Hub-Signature-256: sha256=<hex HMAC of the raw body>)."""

import hashlib
import hmac


def valid_signature(secret: str, body: bytes, header: str | None) -> bool:
    if not header or not header.startswith("sha256="):
        return False
    expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header.removeprefix("sha256="))
