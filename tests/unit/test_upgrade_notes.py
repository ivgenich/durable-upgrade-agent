"""scripts/upgrade_notes.py: which changes need a note in docs/UPGRADING.md, and the escape hatch."""

import subprocess
from pathlib import Path

import pytest

from scripts import upgrade_notes as un

CONFIG = """
from pydantic import AliasChoices, Field

class Settings(BaseSettings):
    database_url: str = "postgresql://x"
    anthropic_api_key: SecretStr | None = Field(
        default=None, validation_alias=AliasChoices("ANTHROPIC_API_KEY", "DDRA_ANTHROPIC_API_KEY")
    )
    max_active_runs: int | None = Field(default=None, gt=0)
    poll_s: float = Field(default=180.0, ge=10)


def missing_for_service(settings):
    needed = [("DDRA_GITHUB_APP_ID", settings.github_app_id)]
    needed.append(("DDRA_REPOS or DDRA_REPO_SETTINGS", settings.repo_list))
    return needed
"""


def test_new_migration_needs_its_name() -> None:
    changes = [
        ("A", "src/ddra/storage/migrations/0005_runs_index.sql"),
        ("M", "src/ddra/storage/migrations/0004_repo_case.sql"),
        ("A", "src/ddra/storage/migrations/__init__.py"),
        ("A", "tests/integration/test_x.sql"),
        ("R100", "src/ddra/storage/migrations/0006_moved.sql"),
    ]
    assert [n.mention for n in un.new_migrations(changes)] == ["0005_runs_index", "0006_moved"]
    # The modified 0004 is no new migration; if it is in the last release, that edit fails on its own.
    released = {"src/ddra/storage/migrations/0004_repo_case.sql"}
    rows = [list(change) for change in changes]
    assert un.released_migration_edits(rows, released, "v0.3.0") == [
        "released migration 0004_repo_case edited (in v0.3.0): deployed databases will refuse to start"
    ]
    assert un.released_migration_edits(rows, set(), "") == []


def test_application_version_change_needs_the_new_version() -> None:
    old, new = 'APPLICATION_VERSION = "ddra-11"\n', 'APPLICATION_VERSION = "ddra-12"\n'
    assert [n.mention for n in un.version_change(old, new)] == ["ddra-12"]
    assert un.version_change(old, old) == []
    assert un.version_change(None, None) == []


@pytest.mark.parametrize(
    "source",
    [
        'APPLICATION_VERSION: str = "ddra-12"\n',
        'from typing import Final\nAPPLICATION_VERSION: Final = "ddra-12"\n',
    ],
)
def test_annotated_application_version_is_read(source: str) -> None:
    assert [n.mention for n in un.version_change('APPLICATION_VERSION = "ddra-11"\n', source)] == ["ddra-12"]


@pytest.mark.parametrize(
    "source",
    [
        'N = 12\nAPPLICATION_VERSION = f"ddra-{N}"\n',
        'APPLICATION_VERSION = "ddra-" + "12"\n',
        "x = 1\n",
        "def broken(:\n",
    ],
)
def test_application_version_no_longer_a_literal_needs_a_note(source: str) -> None:
    needs = un.version_change('APPLICATION_VERSION = "ddra-11"\n', source)
    assert [n.mention for n in needs] == ["APPLICATION_VERSION"]
    assert "no longer a plain string literal" in needs[0].reason


def test_unchanged_settings_need_nothing() -> None:
    assert un.settings_change(CONFIG, CONFIG) == []


def test_optional_new_setting_needs_nothing() -> None:
    new = CONFIG.replace("    poll_s:", "    alert_waiting_h: float = Field(default=6.0, gt=0)\n    poll_s:")
    assert un.settings_change(CONFIG, new) == []


def test_constraint_change_alone_needs_nothing() -> None:
    assert un.settings_change(CONFIG, CONFIG.replace("ge=10", "ge=30")) == []


def test_renamed_setting_needs_the_old_name() -> None:
    new = CONFIG.replace("poll_s:", "poll_interval_s:")
    assert [n.mention for n in un.settings_change(CONFIG, new)] == ["DDRA_POLL_S"]


def test_dropped_alias_needs_that_name() -> None:
    new = CONFIG.replace(', "DDRA_ANTHROPIC_API_KEY"', "")
    assert [n.mention for n in un.settings_change(CONFIG, new)] == ["DDRA_ANTHROPIC_API_KEY"]


def test_plain_alias_is_the_env_name() -> None:
    old = CONFIG.replace("Field(default=180.0, ge=10)", 'Field(default=180.0, ge=10, alias="POLL_SECONDS")')
    new = old.replace('alias="POLL_SECONDS"', 'alias="POLL_INTERVAL"')
    assert [n.mention for n in un.settings_change(old, new)] == ["POLL_SECONDS"]


def test_required_new_setting_needs_its_name() -> None:
    new = CONFIG.replace("    poll_s:", "    region: str\n    zone: str = Field(...)\n    poll_s:")
    assert [n.mention for n in un.settings_change(CONFIG, new)] == ["DDRA_REGION", "DDRA_ZONE"]


def test_changed_default_needs_the_name() -> None:
    new = CONFIG.replace("default=180.0", "default=60.0")
    needs = un.settings_change(CONFIG, new)
    assert [n.mention for n in needs] == ["DDRA_POLL_S"]
    assert "180.0 -> 60.0" in needs[0].reason


def test_newly_required_at_start_needs_the_name() -> None:
    new = CONFIG.replace("    return needed", '    needed.append(("DDRA_BUDGET_USD_PER_DAY", None))\n    return needed')
    assert [n.mention for n in un.settings_change(CONFIG, new)] == ["DDRA_BUDGET_USD_PER_DAY"]


def test_broken_config_at_head_needs_nothing_here() -> None:
    assert un.settings_change(CONFIG, "class Settings(:\n") == []


def test_missing_mentions_reads_the_added_lines() -> None:
    needs = [un.Need("a", "0005_runs_index"), un.Need("b", "ddra-12")]
    assert un.missing_mentions(needs, "| v0.4.0 | `ddra-12` | `0005_runs_index` |") == []
    assert [n.mention for n in un.missing_mentions(needs, "`ddra-12`")] == ["0005_runs_index"]


def test_mentions_match_whole_names() -> None:
    assert [n.mention for n in un.missing_mentions([un.Need("v", "ddra-1")], "goes to `ddra-12`")] == ["ddra-1"]
    assert [n.mention for n in un.missing_mentions([un.Need("s", "DDRA_POLL")], "DDRA_POLL_S")] == ["DDRA_POLL"]
    assert un.missing_mentions([un.Need("v", "ddra-1")], "goes to `ddra-1`.") == []


@pytest.mark.parametrize(
    ("labels", "messages", "expected"),
    [
        (["no-upgrade-note"], "", "label no-upgrade-note"),
        ([], "Fix x\n\nUpgrade-Note: none (test-only migration helper)\n", "none (test-only migration helper)"),
        ([], "Fix x\n\nUpgrade-Note: none ()\n", None),
        ([], "Fix x\n\nUpgrade-Note: none\n", None),
        ([], "Fix x, see the Upgrade-Note: none (inline) rule\n", None),
        (["docs"], "", None),
    ],
)
def test_escape_hatch(labels: list[str], messages: str, expected: str | None) -> None:
    reason = un.escape_reason(labels, messages)
    if expected is None:
        assert reason is None
    else:
        assert reason is not None
        assert expected in reason


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _commit(repo: Path, files: dict[str, str], message: str) -> str:
    for path, text in files.items():
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text(text, encoding="utf-8")
    _git(repo, "add", *files)
    _git(repo, "commit", "-q", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, str]:
    _git(tmp_path, "init", "-q", "-b", "main")
    base = _commit(
        tmp_path,
        {
            un.NOTES: "# Upgrading\n",
            un.VERSION_FILE: 'APPLICATION_VERSION = "ddra-11"\n',
            un.CONFIG_FILE: CONFIG,
            un.MIGRATIONS + "0004_repo_case.sql": "select 1;\n",
        },
        "base",
    )
    monkeypatch.chdir(tmp_path)
    return tmp_path, base


def test_migration_without_a_note_fails(repo: tuple[Path, str]) -> None:
    path, base = repo
    head = _commit(path, {un.MIGRATIONS + "0005_runs_index.sql": "select 1;\n"}, "add a migration")
    code, lines = un.check(base, head, [])
    assert code == 1
    assert "`0005_runs_index`" in lines[-2]


def test_migration_with_a_note_passes(repo: tuple[Path, str]) -> None:
    path, base = repo
    _commit(path, {un.MIGRATIONS + "0005_runs_index.sql": "select 1;\n"}, "add a migration")
    head = _commit(path, {un.NOTES: "# Upgrading\n\nMigration `0005_runs_index`.\n"}, "note it")
    assert un.check(base, head, [])[0] == 0


def test_note_already_in_the_file_does_not_count(repo: tuple[Path, str]) -> None:
    path, _ = repo
    base = _commit(path, {un.NOTES: "# Upgrading\n\nPlanned: ddra-12.\n"}, "an older line naming it")
    head = _commit(path, {un.VERSION_FILE: 'APPLICATION_VERSION = "ddra-12"\n'}, "bump")
    assert un.check(base, head, [])[0] == 1


def test_trailer_lets_it_pass(repo: tuple[Path, str]) -> None:
    path, base = repo
    head = _commit(
        path,
        {un.VERSION_FILE: 'APPLICATION_VERSION = "ddra-12"\n'},
        "bump\n\nUpgrade-Note: none (never released)",
    )
    code, lines = un.check(base, head, [])
    assert code == 0
    assert "never released" in lines[-1]


def test_label_lets_it_pass(repo: tuple[Path, str]) -> None:
    path, base = repo
    head = _commit(path, {un.VERSION_FILE: 'APPLICATION_VERSION = "ddra-12"\n'}, "bump")
    assert un.check(base, head, ["no-upgrade-note"])[0] == 0


def test_docs_only_change_needs_nothing(repo: tuple[Path, str]) -> None:
    path, base = repo
    head = _commit(path, {"README.md": "hi\n"}, "docs")
    assert un.check(base, head, []) == (0, ["upgrade notes: nothing in this change needs one"])


def test_main_reports_a_git_failure(repo: tuple[Path, str], capsys: pytest.CaptureFixture[str]) -> None:
    assert un.main(["--base", "no-such-rev", "--head", "HEAD"]) == 2
    assert "git failed" in capsys.readouterr().err


def _release(path: Path, tag: str = "v0.3.0") -> None:
    _git(path, "tag", tag)


def test_editing_a_released_migration_fails(repo: tuple[Path, str]) -> None:
    path, base = repo
    _release(path)
    head = _commit(path, {un.MIGRATIONS + "0004_repo_case.sql": "select 2;\n"}, "edit a released migration")
    code, lines = un.check(base, head, [])
    assert code == 1
    assert "released migration 0004_repo_case edited (in v0.3.0): deployed databases will refuse to start" in "\n".join(
        lines
    )


def test_deleting_a_released_migration_fails(repo: tuple[Path, str]) -> None:
    path, base = repo
    _release(path)
    _git(path, "rm", "-q", un.MIGRATIONS + "0004_repo_case.sql")
    _git(path, "commit", "-q", "-m", "drop it")
    code, lines = un.check(base, _git(path, "rev-parse", "HEAD"), [])
    assert code == 1
    assert "released migration 0004_repo_case deleted (in v0.3.0)" in "\n".join(lines)


def test_renaming_a_released_migration_fails(repo: tuple[Path, str]) -> None:
    path, base = repo
    _release(path)
    _git(path, "mv", un.MIGRATIONS + "0004_repo_case.sql", un.MIGRATIONS + "0004_renamed.sql")
    _git(path, "commit", "-q", "-m", "rename it")
    code, lines = un.check(base, _git(path, "rev-parse", "HEAD"), [])
    assert code == 1
    assert "released migration 0004_repo_case deleted (in v0.3.0)" in "\n".join(lines)


def test_a_note_does_not_excuse_a_released_migration_edit(repo: tuple[Path, str]) -> None:
    path, base = repo
    _release(path)
    _commit(path, {un.MIGRATIONS + "0004_repo_case.sql": "select 2;\n"}, "edit")
    head = _commit(path, {un.NOTES: "# Upgrading\n\n`0004_repo_case` changed.\n"}, "note it")
    assert un.check(base, head, [])[0] == 1


def test_the_escape_hatch_lets_a_released_migration_edit_pass(repo: tuple[Path, str]) -> None:
    path, base = repo
    _release(path)
    head = _commit(
        path, {un.MIGRATIONS + "0004_repo_case.sql": "-- a comment\nselect 1;\n"}, "x\n\nUpgrade-Note: none (test)"
    )
    code, lines = un.check(base, head, [])
    assert code == 0
    assert "Upgrade-Note: none (test)" in lines[-1]


def test_editing_a_migration_added_since_the_release_is_fine(repo: tuple[Path, str]) -> None:
    path, _ = repo
    _release(path)
    base = _commit(path, {un.MIGRATIONS + "0005_new.sql": "select 1;\n"}, "added after the release")
    head = _commit(path, {un.MIGRATIONS + "0005_new.sql": "select 2;\n"}, "fix it before release")
    assert un.check(base, head, []) == (0, ["upgrade notes: nothing in this change needs one"])


def test_no_release_tag_is_said(repo: tuple[Path, str], capsys: pytest.CaptureFixture[str]) -> None:
    path, base = repo
    head = _commit(path, {un.MIGRATIONS + "0004_repo_case.sql": "select 2;\n"}, "edit, no tag to compare with")
    assert un.check(base, head, [])[0] == 0
    assert "no release tag found; released migrations not checked" in capsys.readouterr().err


def test_a_release_tag_is_not_warned_about(repo: tuple[Path, str], capsys: pytest.CaptureFixture[str]) -> None:
    path, base = repo
    _release(path)
    head = _commit(path, {"README.md": "hi\n"}, "docs")
    assert un.check(base, head, [])[0] == 0
    assert "no release tag" not in capsys.readouterr().err
