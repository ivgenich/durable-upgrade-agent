"""Settings: a copied .env.example gives the defaults, blanks are unset, and importing the app reads no settings."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from ddra.core.config import SETUP_ENV_FILE, Settings, env_files, missing_for_service, require_service

ROOT = Path(__file__).parents[2]
NO_FILES = (ROOT / "does-not-exist.env",)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in list(os.environ):
        if name.startswith("DDRA_") or name == "ANTHROPIC_API_KEY":
            monkeypatch.delenv(name)


def test_the_example_file_gives_the_defaults() -> None:
    s = Settings(_env_file=ROOT / ".env.example")  # type: ignore[call-arg]
    d = Settings(_env_file=NO_FILES)  # type: ignore[call-arg]
    assert s.database_url == d.database_url == "postgresql://postgres:ddra@127.0.0.1:55432/ddra"
    assert s.model == d.model == "claude-sonnet-5-5"
    assert s.github_app_id is None
    assert s.github_private_key_path is None  # a blank path is unset, never Path('.')
    assert s.webhook_secret is None
    assert s.anthropic_api_key is None
    assert s.budget_usd_per_day is None
    assert (s.push_policy, s.effort, s.budget_usd_per_run) == ("approve_first", "medium", 2.0)


def test_the_example_file_names_every_setting() -> None:
    text = (ROOT / ".env.example").read_text()
    for name, field in Settings.model_fields.items():
        alias = "ANTHROPIC_API_KEY" if name == "anthropic_api_key" else f"DDRA_{name.upper()}"
        assert f"\n{alias}=" in text, (field, alias)


def test_blank_values_in_code_are_unset_too() -> None:
    s = Settings(_env_file=NO_FILES, github_private_key_path="", github_app_slug=" ")  # type: ignore[call-arg,arg-type]
    assert s.github_private_key_path is None
    assert s.github_app_slug is None


def test_api_key_from_an_env_file_is_a_secret(tmp_path: Path) -> None:
    env = tmp_path / ".env"
    env.write_text("ANTHROPIC_API_KEY=sk-test-123\n")
    s = Settings(_env_file=env)  # type: ignore[call-arg]
    assert s.anthropic_api_key is not None
    assert s.anthropic_api_key.get_secret_value() == "sk-test-123"
    assert "sk-test-123" not in repr(s)
    assert "sk-test-123" not in str(s.model_dump())


def test_service_check_names_every_missing_setting(tmp_path: Path) -> None:
    s = Settings(_env_file=NO_FILES, github_private_key_path=tmp_path / "nope.pem")  # type: ignore[call-arg]
    missing = missing_for_service(s)
    assert "DDRA_GITHUB_APP_ID" in missing
    assert "ANTHROPIC_API_KEY" in missing
    assert "DDRA_WEBHOOK_SECRET" in missing
    assert "DDRA_BUDGET_USD_PER_DAY" in missing  # required, with no default amount
    assert any("no file at" in m for m in missing)
    with pytest.raises(RuntimeError, match="DDRA_GITHUB_APP_SLUG"):
        require_service(s)


def test_importing_the_app_module_reads_no_settings(tmp_path: Path) -> None:
    """A broken .env in the working directory must not break `import ddra.app.main` (pytest collection, tools)."""
    (tmp_path / ".env").write_text("DDRA_GITHUB_APP_ID=not-a-number\n")
    env = {k: v for k, v in os.environ.items() if not k.startswith("DDRA_") and k != "ANTHROPIC_API_KEY"}
    code = "import ddra.app.main as m; assert callable(m.create_app)"
    done = subprocess.run([sys.executable, "-c", code], cwd=tmp_path, env=env, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr[-2000:]


def test_the_settings_file_owner_and_the_mac_override_read_from_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DDRA_REPO_SETTINGS_OWNER", "")
    assert Settings(_env_file=NO_FILES).repo_settings_owner is None  # type: ignore[call-arg]
    monkeypatch.setenv("DDRA_REPO_SETTINGS_OWNER", "ddra-admin")
    monkeypatch.setenv("DDRA_REPO_SETTINGS_SELF_OWNED", "true")
    s = Settings(_env_file=NO_FILES)  # type: ignore[call-arg]
    assert (s.repo_settings_owner, s.repo_settings_self_owned) == ("ddra-admin", True)


def test_the_explicit_marker_turns_the_env_files_off() -> None:
    assert env_files({"DDRA_ENV_FILES": "none"}) == ()
    assert env_files({}) == (SETUP_ENV_FILE, ".env")  # unset: as before
    assert env_files({"INVOCATION_ID": "abc"}) == (SETUP_ENV_FILE, ".env")  # inherited by any systemd child


@pytest.mark.parametrize(("marker", "seen"), [("", "True"), ("none", "False")])
def test_a_dot_env_in_the_working_folder_cannot_turn_on_the_override_with_the_marker(
    tmp_path: Path, marker: str, seen: str
) -> None:
    """The service's user owns its working folder: with the units' marker only /etc/ddra (the environment) counts."""
    (tmp_path / ".env").write_text("DDRA_REPO_SETTINGS_SELF_OWNED=true\n")
    env = {k: v for k, v in os.environ.items() if not k.startswith("DDRA_")}
    env["HOME"] = str(tmp_path)  # no ~/.config/ddra/ddra.env of the real user
    if marker:
        env["DDRA_ENV_FILES"] = marker
    code = "from ddra.core.config import Settings; print(Settings().repo_settings_self_owned)"
    done = subprocess.run([sys.executable, "-c", code], cwd=tmp_path, env=env, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr[-2000:]
    assert done.stdout.strip() == seen
