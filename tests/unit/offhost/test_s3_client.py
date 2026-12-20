"""The built-in S3 client against a stand-in server (httpx.MockTransport): path-style URLs, a signed body hash,
the HTTP status (never the body or a credential) on failure, and a 0600 download."""

import hashlib
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from ddra.offhost.s3 import S3Transport, parse_dest
from ddra.offhost.transport import CopyError

SECRET = "s3cret-Key/with+chars"


def _raw(status: int, body: bytes, headers: dict[str, str] | None = None) -> httpx.Response:
    """An answer whose body is still a stream, as from the network (iter_raw reads it)."""
    return httpx.Response(status, headers=headers, stream=httpx.ByteStream(body))


def _client(handler: httpx.MockTransport) -> S3Transport:
    return S3Transport(
        "https://r2.example.test",
        "auto",
        "bucket",
        "ddra/host1",
        "AKIDEXAMPLE",
        SECRET,
        client=lambda: httpx.Client(transport=handler),
        clock=lambda: datetime(2026, 12, 20, 3, 15, tzinfo=UTC),
    )


def test_put_is_path_style_and_signs_the_body_hash(tmp_path: Path) -> None:
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        request.read()
        seen.append(request)
        return httpx.Response(200)

    src = tmp_path / "x.enc"
    src.write_bytes(b"sealed bytes" * 1000)
    _client(httpx.MockTransport(handle)).put(src, "ddra-1.dump.enc")
    (req,) = seen
    assert str(req.url) == "https://r2.example.test/bucket/ddra/host1/ddra-1.dump.enc"
    assert req.headers["x-amz-content-sha256"] == hashlib.sha256(src.read_bytes()).hexdigest()
    assert req.headers["content-length"] == str(src.stat().st_size)
    assert req.content == src.read_bytes()
    auth = req.headers["authorization"]
    assert auth.startswith("AWS4-HMAC-SHA256 Credential=AKIDEXAMPLE/20261220/auto/s3/aws4_request")
    assert SECRET not in auth


def test_a_refused_upload_names_the_status_only(tmp_path: Path) -> None:
    body = f"<Error><Message>bad key {SECRET}</Message></Error>"
    t = _client(httpx.MockTransport(lambda r: httpx.Response(403, text=body)))
    src = tmp_path / "x.enc"
    src.write_bytes(b"a")
    with pytest.raises(CopyError) as info:
        t.put(src, "x.enc")
    assert str(info.value) == "S3 upload answered HTTP 403"


def test_get_writes_a_private_file_and_a_missing_object_is_an_error(tmp_path: Path) -> None:
    ok = _client(httpx.MockTransport(lambda r: _raw(200, b"stored")))
    out = tmp_path / "back"
    ok.get("x.enc", out, max_bytes=100)
    assert out.read_bytes() == b"stored"
    assert out.stat().st_mode & 0o777 == 0o600
    missing = _client(httpx.MockTransport(lambda r: httpx.Response(404)))
    with pytest.raises(CopyError, match="HTTP 404"):
        missing.get("x.enc", tmp_path / "none", max_bytes=100)


def test_a_network_error_names_its_type_only(tmp_path: Path) -> None:
    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"cannot reach {SECRET}")

    with pytest.raises(CopyError) as info:
        _client(httpx.MockTransport(boom)).get("x.enc", tmp_path / "b", max_bytes=100)
    assert str(info.value) == "S3 download did not complete (ConnectError)"


def test_the_destination_is_bucket_and_prefix() -> None:
    assert parse_dest("s3://b/one/two/") == ("b", "one/two")
    assert parse_dest("s3://b") == ("b", "")
    with pytest.raises(CopyError):
        parse_dest("https://b/x")
