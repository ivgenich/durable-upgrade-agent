"""A misspelled DDRA_* name stops ddra-serve and ddra-live (core/setting_names.py); every name ddra reads is known."""

import os
import re
import subprocess
from pathlib import Path

import pytest

from ddra.app import main
from ddra.console.errors import explain
from ddra.core import setting_names
from ddra.core.setting_names import UnknownSettingError, check, unknown
from ddra.live import run_pr

ROOT = Path(__file__).parents[2]
NONE = {"DDRA_ENV_FILES": "none"}
# In the code and the docs, but never in the service's own environment: what ddra puts into a sandbox or a child
# process, and stand-ins in tests and docs.
INSIDE = {
    "DDRA_BC_PHASE", "DDRA_CANARY_SECRET", "DDRA_DB_BASE", "DDRA_EDGE_SPEC", "DDRA_METADATA", "DDRA_NPM_GUARD",
    "DDRA_NPM_KEY", "DDRA_NPM_KEY_FD", "DDRA_NPM_KEY_FILE", "DDRA_NPM_REPORT", "DDRA_POLL", "DDRA_PROBE_SECRET",
    "DDRA_REGION", "DDRA_RUN_NONCE", "DDRA_SDISTS", "DDRA_SIG_SPEC", "DDRA_X", "DDRA_ZONE",
}  # fmt: skip


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in list(os.environ):
        if name.startswith("DDRA_"):
            monkeypatch.delenv(name)


def test_every_name_in_the_repository_is_known() -> None:
    """A new setting that some command reads must be added, or an operator who sets it could not start the service."""
    me = Path(__file__).relative_to(ROOT).as_posix()
    files = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    skip = (me, "CHANGELOG.md", "docs/release-notes/", "docs/UPGRADING.md", "results/", "benchmarks/")
    found: set[str] = set()
    for name in files.split("\0"):
        path = ROOT / name
        if name and not name.startswith(skip) and path.is_file() and path.stat().st_size < 1_000_000:
            text = path.read_bytes().decode(errors="replace")
            found |= set(re.findall(r"(?<![A-Za-z0-9_])DDRA_[A-Z0-9_]*[A-Z0-9](?![A-Za-z0-9_*])", text))
    assert "DDRA_REQUIRE_SANDBOX_RUNTIME" in found
    assert set(unknown(found)) - INSIDE == set()


def test_a_misspelled_name_is_refused_with_the_right_one_and_no_value() -> None:
    with pytest.raises(UnknownSettingError) as err:
        check({**NONE, "DDRA_REQUIRE_SANBOX_RUNTIME": "runsc-value", "PATH": "/bin", "DDRA_REPOS": "a/b"})
    said = str(err.value)
    assert "unknown setting DDRA_REQUIRE_SANBOX_RUNTIME in the environment" in said
    assert "did you mean DDRA_REQUIRE_SANDBOX_RUNTIME?" in said
    assert "runsc-value" not in said
    assert explain(err.value) == said  # shown as it is, not as an unexpected error


def test_every_wrong_name_is_named_at_once() -> None:
    with pytest.raises(UnknownSettingError, match=r"DDRA_AAAA.*; .*DDRA_ZZZZ"):
        check({**NONE, "DDRA_ZZZZ": "1", "DDRA_AAAA": "1"})


@pytest.mark.parametrize("env", [{}, {"DDRA_WHAT": ""}, {"DDRA_WHAT": "  "}, {"ddra_repos": "a/b"}, {"XDDRA_A": "1"}])
def test_blank_lower_case_and_foreign_names_pass(env: dict[str, str]) -> None:
    check({**NONE, **env})


def test_the_settings_files_are_read_too(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    file = tmp_path / ".env"
    file.write_text("# DDRA_COMMENTED=1\nDDRA_BUDGET_USD_PER_DAYS=5\nOTHER=1\n")
    monkeypatch.setattr(setting_names, "env_files", lambda _env: (tmp_path / "missing.env", file))
    with pytest.raises(UnknownSettingError, match=r"DDRA_BUDGET_USD_PER_DAYS in .*\.env \(did you mean") as err:
        check({})
    assert "COMMENTED" not in str(err.value)


def test_only_none_turns_the_files_off() -> None:
    with pytest.raises(UnknownSettingError, match="DDRA_ENV_FILES can only be none"):
        check({"DDRA_ENV_FILES": "None "})


WRONG = r"DDRA_MODLE.*did you mean DDRA_MODEL"


def test_both_commands_check_before_anything_else(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("DDRA_ENV_FILES", "none")
    monkeypatch.setenv("DDRA_MODLE", "x")
    with pytest.raises(UnknownSettingError, match=WRONG):
        main.create_app()
    with pytest.raises(SystemExit) as left:
        run_pr.main(["o/r", "1"])
    assert left.value.code == 1
    assert re.search(WRONG, capsys.readouterr().err)
