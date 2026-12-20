"""Which destination the settings name, and how to reach it. None when DDRA_BACKUP_COPY_TO is blank (off)."""

import shlex
from dataclasses import dataclass
from pathlib import Path

from ddra.core.config import Settings
from ddra.offhost.command import CommandTransport
from ddra.offhost.s3 import S3Transport, parse_dest, plain_http_warning
from ddra.offhost.transport import CopyError, Transport


@dataclass(frozen=True)
class CopyConfig:
    transport: Transport
    key_file: Path
    warning: str | None = None  # printed with each copy, never sent as an alert


def _argv(command: str) -> tuple[str, ...]:
    try:
        argv = tuple(shlex.split(command))
    except ValueError:
        raise CopyError("DDRA_BACKUP_COPY_COMMAND cannot be split (an unbalanced quote?)") from None
    if not argv:
        raise CopyError("DDRA_BACKUP_COPY_COMMAND is empty")
    return argv


def from_settings(s: Settings) -> CopyConfig | None:
    """Raises CopyError for a half-set configuration, naming the missing setting."""
    dest = (s.backup_copy_to or "").strip()
    if not dest:
        return None
    if s.backup_copy_key_file is None:
        raise CopyError("DDRA_BACKUP_COPY_TO is set but DDRA_BACKUP_COPY_KEY_FILE is not: copies are always encrypted")
    if s.backup_copy_command:
        return CopyConfig(CommandTransport(_argv(s.backup_copy_command), dest), s.backup_copy_key_file)
    if not dest.startswith("s3://"):
        raise CopyError("DDRA_BACKUP_COPY_TO is not s3://...: set DDRA_BACKUP_COPY_COMMAND to a copy tool for it")
    bucket, prefix = parse_dest(dest)
    secret = s.backup_s3_secret_access_key
    if not s.backup_s3_access_key_id or secret is None:
        raise CopyError(
            "the built-in S3 client needs DDRA_BACKUP_S3_ACCESS_KEY_ID and DDRA_BACKUP_S3_SECRET_ACCESS_KEY"
        )
    region = s.backup_s3_region.strip() or "us-east-1"
    endpoint = s.backup_s3_endpoint or f"https://s3.{region}.amazonaws.com"
    transport = S3Transport(endpoint, region, bucket, prefix, s.backup_s3_access_key_id, secret.get_secret_value())
    return CopyConfig(transport, s.backup_copy_key_file, plain_http_warning(endpoint))
