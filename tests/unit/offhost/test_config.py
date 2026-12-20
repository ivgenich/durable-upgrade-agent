"""Which transport the settings pick, and a clear refusal for a half-set configuration."""

from pathlib import Path

import pytest

from ddra.offhost import config
from ddra.offhost.command import CommandTransport
from ddra.offhost.s3 import S3Transport
from ddra.offhost.transport import CopyError

from .helpers import settings

KEY = Path("/k")


def test_blank_destination_is_off() -> None:
    assert config.from_settings(settings()) is None
    assert config.from_settings(settings(backup_copy_to=" ")) is None


def test_a_destination_needs_a_key_file() -> None:
    with pytest.raises(CopyError, match="DDRA_BACKUP_COPY_KEY_FILE"):
        config.from_settings(settings(backup_copy_to="s3://b/p"))


def test_a_command_wins_for_any_destination() -> None:
    cfg = config.from_settings(
        settings(backup_copy_to="s3://b/p", backup_copy_command="aws s3 cp", backup_copy_key_file=KEY)
    )
    assert cfg is not None
    assert cfg.transport == CommandTransport(("aws", "s3", "cp"), "s3://b/p")


def test_s3_without_a_command_uses_the_built_in_client() -> None:
    cfg = config.from_settings(
        settings(
            backup_copy_to="s3://bkt/ddra",
            backup_copy_key_file=KEY,
            backup_s3_region="eu-west-1",
            backup_s3_access_key_id="AKID",
            backup_s3_secret_access_key="sekret",
        )
    )
    assert cfg is not None
    assert isinstance(cfg.transport, S3Transport)
    assert (cfg.transport.endpoint, cfg.transport.bucket, cfg.transport.prefix) == (
        "https://s3.eu-west-1.amazonaws.com",
        "bkt",
        "ddra",
    )
    assert "sekret" not in repr(cfg)


def test_s3_needs_credentials_and_other_destinations_need_a_command() -> None:
    with pytest.raises(CopyError, match="ACCESS_KEY_ID"):
        config.from_settings(settings(backup_copy_to="s3://b", backup_copy_key_file=KEY))
    with pytest.raises(CopyError, match="DDRA_BACKUP_COPY_COMMAND"):
        config.from_settings(settings(backup_copy_to="nas:/backups", backup_copy_key_file=KEY))
