import json
from pathlib import Path

import httpx
import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from ddra.github.app_auth import InstallationTokens, app_jwt
from ddra.github.client import GitHubClient


def _key() -> tuple[str, str]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    ).decode()
    public = (
        key.public_key()
        .public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        .decode()
    )
    return private, public


def test_jwt_claims() -> None:
    private, public = _key()
    token = app_jwt(42, private, now=1_000_000)
    claims = jwt.decode(token, public, algorithms=["RS256"], options={"verify_exp": False, "verify_iat": False})
    assert claims == {"iat": 999_940, "exp": 1_000_480, "iss": "42"}


def test_installation_token_is_scoped_to_the_repo_and_cached(tmp_path: Path) -> None:
    private, public = _key()
    pem = tmp_path / "app.pem"
    pem.write_text(private)
    seen: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        jwt.decode(req.headers["authorization"].removeprefix("Bearer "), public, algorithms=["RS256"])
        if req.url.path == "/repos/o/r/installation":
            return httpx.Response(200, json={"id": 7})
        assert req.url.path == "/app/installations/7/access_tokens"
        assert json.loads(req.content) == {"repositories": ["r"]}
        return httpx.Response(201, json={"token": "ghs_test", "expires_at": "2099-01-01T00:00:00Z"})

    tokens = InstallationTokens(42, pem, GitHubClient(httpx.Client(transport=httpx.MockTransport(handler))))
    assert tokens.token_for("o/r") == "ghs_test"
    assert tokens.token_for("o/r") == "ghs_test"
    assert len(seen) == 2  # second call served from cache
