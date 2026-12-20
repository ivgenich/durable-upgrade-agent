"""AWS Signature Version 4 for one S3 request, header form. Pure functions: no I/O, no clock.

Follows https://docs.aws.amazon.com/AmazonS3/latest/API/sig-v4-header-based-auth.html; the unit test checks the
GET Object example from that page. Only what the off-host copy needs: no query string, no session token.
"""

import hashlib
import hmac
from datetime import datetime
from urllib.parse import quote

ALGORITHM = "AWS4-HMAC-SHA256"
EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()


def _hmac(key: bytes, text: str) -> bytes:
    return hmac.new(key, text.encode(), hashlib.sha256).digest()


def uri_path(path: str) -> str:
    """Each path segment percent-encoded as S3 expects (unreserved characters and `/` kept)."""
    return quote(path, safe="/-_.~")


def sign(
    *,
    method: str,
    host: str,
    path: str,
    headers: dict[str, str],
    payload_sha256: str,
    access_key: str,
    secret_key: str,
    region: str,
    when: datetime,
    service: str = "s3",
) -> dict[str, str]:
    """The headers to send: `headers` plus host, x-amz-date, x-amz-content-sha256 and Authorization.
    `path` is already encoded (uri_path)."""
    amz_date = when.strftime("%Y%m%dT%H%M%SZ")
    day = amz_date[:8]
    all_headers = {**headers, "host": host, "x-amz-date": amz_date, "x-amz-content-sha256": payload_sha256}
    canon = {k.lower().strip(): " ".join(v.strip().split()) for k, v in all_headers.items()}
    names = sorted(canon)
    signed = ";".join(names)
    canonical = "\n".join([method, path, "", *(f"{n}:{canon[n]}" for n in names), "", signed, payload_sha256])
    scope = f"{day}/{region}/{service}/aws4_request"
    to_sign = "\n".join([ALGORITHM, amz_date, scope, hashlib.sha256(canonical.encode()).hexdigest()])
    key = _hmac(_hmac(_hmac(_hmac(f"AWS4{secret_key}".encode(), day), region), service), "aws4_request")
    signature = hmac.new(key, to_sign.encode(), hashlib.sha256).hexdigest()
    auth = f"{ALGORITHM} Credential={access_key}/{scope}, SignedHeaders={signed}, Signature={signature}"
    return {**all_headers, "Authorization": auth}
