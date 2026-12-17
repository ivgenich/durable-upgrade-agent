"""`<NAME>_FILE` secrets for the compose stack."""

from pathlib import Path

import pytest

from ddra.core import secret_files
from ddra.core.secret_files import SecretFileError


def test_a_file_fills_the_variable(tmp_path: Path) -> None:
    (tmp_path / "key").write_text("stand-in-key\n")
    env = {"ANTHROPIC_API_KEY_FILE": str(tmp_path / "key")}
    assert secret_files.load(env) == ["ANTHROPIC_API_KEY"]
    assert env["ANTHROPIC_API_KEY"] == "stand-in-key"


def test_an_empty_file_counts_as_unset(tmp_path: Path) -> None:
    (tmp_path / "secret").write_text("\n")
    env = {"DDRA_WEBHOOK_SECRET_FILE": str(tmp_path / "secret")}
    assert secret_files.load(env) == []
    assert "DDRA_WEBHOOK_SECRET" not in env


def test_both_set_is_refused(tmp_path: Path) -> None:
    (tmp_path / "url").write_text("postgresql://x")
    with pytest.raises(SecretFileError, match="both DDRA_DATABASE_URL and DDRA_DATABASE_URL_FILE"):
        secret_files.load({"DDRA_DATABASE_URL": "postgresql://y", "DDRA_DATABASE_URL_FILE": str(tmp_path / "url")})


def test_an_unreadable_file_names_the_setting_not_a_value(tmp_path: Path) -> None:
    with pytest.raises(SecretFileError, match="ANTHROPIC_API_KEY_FILE: cannot read") as info:
        secret_files.load({"ANTHROPIC_API_KEY_FILE": str(tmp_path / "missing")})
    assert "FileNotFoundError" in str(info.value)


def test_nothing_set_changes_nothing() -> None:
    env: dict[str, str] = {}
    assert secret_files.load(env) == []
    assert env == {}
