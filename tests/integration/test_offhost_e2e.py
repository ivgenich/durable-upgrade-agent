"""Off-host copy end to end, $0 and local: a real pg_dump of a migrated database, encrypted, sent to a local
S3-compatible server (versitygw, started by scripts/offhost_e2e.sh) with the built-in client, read back, fetched,
decrypted and restored into a new database with the same row counts. A copy changed in the bucket by someone
without the key is refused. The command hook (`cp` into a folder) runs the same path.

Needs DDRA_TEST_DATABASE_URL, the Postgres container DDRA_TEST_PG_CONTAINER (a name or id; default ddra-spike-pg)
for pg_dump/pg_restore, and DDRA_TEST_S3_ENDPOINT, DDRA_TEST_S3_ACCESS_KEY, DDRA_TEST_S3_SECRET for the S3 part.
CI sets all of them (.github/workflows/ci.yml: the Postgres service container's id and an s3 service).
"""

import os
import shutil
import subprocess
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import httpx
import psycopg
import pytest

from ddra.mac import backup
from ddra.offhost import copy, sigv4, status
from ddra.offhost.command import CommandTransport
from ddra.offhost.config import CopyConfig
from ddra.offhost.envelope import EnvelopeError
from ddra.offhost.s3 import S3Transport
from ddra.storage import runs
from ddra.storage.db import Conn
from tests.helpers import db_url

pytestmark = pytest.mark.integration
ENDPOINT = os.environ.get("DDRA_TEST_S3_ENDPOINT", "")
ACCESS = os.environ.get("DDRA_TEST_S3_ACCESS_KEY", "")
SECRET = os.environ.get("DDRA_TEST_S3_SECRET", "")
CONTAINER = os.environ.get("DDRA_TEST_PG_CONTAINER", "ddra-spike-pg")


def _has_container() -> bool:
    """pg_dump and pg_restore run inside the Postgres container DDRA_TEST_PG_CONTAINER (CI: the service's id)."""
    if shutil.which("docker") is None:
        return False
    done = subprocess.run(["docker", "inspect", CONTAINER], capture_output=True, check=False)
    return done.returncode == 0


NO_CONTAINER = pytest.mark.skipif(
    not _has_container(), reason=f"Postgres container {CONTAINER!r} not found: set DDRA_TEST_PG_CONTAINER"
)
TOOLS = backup.Tools(prefix=("docker", "exec", "-i", "-e", "PGPASSWORD", CONTAINER), host="127.0.0.1:5432")


def _key(tmp: Path) -> Path:
    path = tmp / "copy.key"
    path.write_text(os.urandom(32).hex())
    path.chmod(0o600)
    return path


@pytest.fixture
def target(conn: Conn) -> Iterator[str]:
    name = f"ddra_offhost_{uuid.uuid4().hex[:8]}"
    url = db_url(conn).rsplit("/", 1)[0] + f"/{name}"
    yield url
    admin = os.environ["DDRA_TEST_DATABASE_URL"]
    with psycopg.connect(admin, autocommit=True) as c:
        c.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


def _dump(conn: Conn, tmp: Path) -> tuple[Path, Path]:
    for pr in (1, 2, 3):
        runs.create(conn, repo="acme/widget", pr_number=pr, head_sha="a" * 40, base_sha="b" * 40)
    conn.commit()
    backups = tmp / "backups"
    return backups, backup.backup(db_url(conn), backups, tools=TOOLS)


def _restore_matches(conn: Conn, fetched: Path, target: str) -> None:
    backup.restore(fetched, target, tools=TOOLS)
    source = backup.row_counts(db_url(conn))
    assert source["public.repair_runs"] == 3
    assert backup.row_counts(target) == source


def _make_bucket(bucket: str) -> None:
    url = httpx.URL(ENDPOINT)
    path = f"/{bucket}"
    headers = sigv4.sign(
        method="PUT",
        host=url.netloc.decode(),
        path=path,
        headers={},
        payload_sha256=sigv4.EMPTY_SHA256,
        access_key=ACCESS,
        secret_key=SECRET,
        region="us-east-1",
        when=datetime.now(UTC),
    )
    status_code = httpx.put(f"{ENDPOINT.rstrip('/')}{path}", headers=headers).status_code
    assert status_code in (200, 409), status_code


@NO_CONTAINER
@pytest.mark.skipif(not (ENDPOINT and ACCESS and SECRET), reason="DDRA_TEST_S3_* not set: run scripts/offhost_e2e.sh")
def test_s3_copy_read_back_fetch_and_restore(conn: Conn, target: str, tmp_path: Path) -> None:
    bucket = f"ddra-e2e-{uuid.uuid4().hex[:8]}"
    _make_bucket(bucket)
    s3 = S3Transport(ENDPOINT, "us-east-1", bucket, "host1/nightly", ACCESS, SECRET)
    cfg = CopyConfig(s3, _key(tmp_path))
    backups, dump = _dump(conn, tmp_path)
    done = copy.send(dump, cfg, backups)
    found = status.read(backups)
    assert found is not None
    assert found.last_ok_name == done.name
    fetched = copy.fetch(cfg, done.name, tmp_path / "restore")
    assert fetched.read_bytes() == dump.read_bytes()
    _restore_matches(conn, fetched, target)

    # Someone with bucket access but not the key replaces the copy: fetch refuses it and writes no dump.
    bad = tmp_path / "bad.enc"
    raw = bytearray((tmp_path / "restore" / dump.name).read_bytes())
    bad.write_bytes(b"DDRA-OFFHOST-1\n" + bytes(raw))
    s3.put(bad, done.name)
    with pytest.raises(EnvelopeError):
        copy.fetch(cfg, done.name, tmp_path / "restore2")
    assert not (tmp_path / "restore2" / dump.name).exists()


@NO_CONTAINER
def test_command_hook_copy_fetch_and_restore(conn: Conn, target: str, tmp_path: Path) -> None:
    remote = tmp_path / "remote"
    remote.mkdir()
    cfg = CopyConfig(CommandTransport(("cp",), str(remote)), _key(tmp_path))
    backups, dump = _dump(conn, tmp_path)
    done = copy.send(dump, cfg, backups)
    assert (remote / done.name).stat().st_size == done.size
    fetched = copy.fetch(cfg, done.name, tmp_path / "restore")
    _restore_matches(conn, fetched, target)
