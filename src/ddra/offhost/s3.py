"""A small S3 client for the off-host copy: one PUT and one GET of a single object, path-style, signed with SigV4
(offhost/sigv4.py) over httpx. For AWS S3, Backblaze B2, Cloudflare R2 and MinIO, which take the same requests.

Used when DDRA_BACKUP_COPY_TO starts with `s3://` and no DDRA_BACKUP_COPY_COMMAND is set. The PUT signs the
body's SHA-256, so the server refuses a body that changed on the way. One PUT holds at most 5 GiB (S3's limit for a
single request); larger dumps need the command hook with a tool that uploads in parts (`aws s3 cp`, `rclone`).
Credentials: DDRA_BACKUP_S3_ACCESS_KEY_ID and DDRA_BACKUP_S3_SECRET_ACCESS_KEY; they are never printed. A failure
names the HTTP status, never the response body.
"""

import hashlib
import os
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from ddra.offhost import sigv4
from ddra.offhost.transport import CopyError

TIMEOUT = httpx.Timeout(60.0)
CHUNK = 1 << 20
MAX_PUT_BYTES = 5 * 1024**3


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(CHUNK):
            h.update(chunk)
    return h.hexdigest()


def _chunks(path: Path) -> Iterator[bytes]:
    with path.open("rb") as f:
        while chunk := f.read(CHUNK):
            yield chunk


def parse_dest(dest: str) -> tuple[str, str]:
    """`s3://bucket/some/prefix` -> (bucket, prefix without slashes at the ends)."""
    parts = urlsplit(dest)
    if parts.scheme != "s3" or not parts.netloc:
        raise CopyError("DDRA_BACKUP_COPY_TO must look like s3://bucket/prefix for the built-in S3 client")
    return parts.netloc, parts.path.strip("/")


@dataclass(frozen=True)
class S3Transport:
    endpoint: str  # https://s3.<region>.amazonaws.com, https://<account>.r2.cloudflarestorage.com, ...
    region: str
    bucket: str
    prefix: str
    access_key: str = field(repr=False)
    secret_key: str = field(repr=False)
    client: Callable[[], httpx.Client] = field(default=lambda: httpx.Client(timeout=TIMEOUT), compare=False)
    clock: Callable[[], datetime] = field(default=lambda: datetime.now(UTC), compare=False)

    def _target(self, name: str) -> tuple[str, str, str]:
        url = urlsplit(self.endpoint.rstrip("/"))
        if url.scheme not in ("https", "http") or not url.netloc:
            raise CopyError("DDRA_BACKUP_S3_ENDPOINT must be an http(s) URL")
        key = f"{self.prefix}/{name}" if self.prefix else name
        path = sigv4.uri_path(f"{url.path}/{self.bucket}/{key}")
        return f"{url.scheme}://{url.netloc}{path}", url.netloc, path

    def _headers(self, method: str, name: str, payload: str, extra: dict[str, str]) -> tuple[str, dict[str, str]]:
        url, host, path = self._target(name)
        headers = sigv4.sign(
            method=method,
            host=host,
            path=path,
            headers=extra,
            payload_sha256=payload,
            access_key=self.access_key,
            secret_key=self.secret_key,
            region=self.region,
            when=self.clock(),
        )
        return url, headers

    def put(self, local: Path, name: str) -> None:
        size = local.stat().st_size
        if size > MAX_PUT_BYTES:
            raise CopyError("the copy is over 5 GiB: use DDRA_BACKUP_COPY_COMMAND with a multipart tool")
        url, headers = self._headers("PUT", name, _sha256(local), {"content-length": str(size)})
        try:
            with self.client() as c:
                status = c.put(url, headers=headers, content=_chunks(local)).status_code
        except httpx.HTTPError as exc:
            raise CopyError(f"S3 upload did not complete ({type(exc).__name__})") from None
        if not 200 <= status < 300:
            raise CopyError(f"S3 upload answered HTTP {status}")

    def get(self, name: str, local: Path) -> None:
        url, headers = self._headers("GET", name, sigv4.EMPTY_SHA256, {})
        try:
            with self.client() as c, c.stream("GET", url, headers=headers) as r:
                if r.status_code != 200:
                    raise CopyError(f"S3 download answered HTTP {r.status_code}")
                local.unlink(missing_ok=True)
                with os.fdopen(os.open(local, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as out:
                    for chunk in r.iter_bytes(CHUNK):
                        out.write(chunk)
        except httpx.HTTPError as exc:
            raise CopyError(f"S3 download did not complete ({type(exc).__name__})") from None

    def describe(self) -> str:
        return "S3 (built-in client)"
