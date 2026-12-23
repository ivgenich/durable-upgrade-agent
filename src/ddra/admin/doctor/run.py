"""Gather the facts once, run every check in order, print one line each, and return the exit code."""

import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import TextIO

import psycopg

from ddra.admin.doctor import (
    checks_app,
    checks_lockfile,
    checks_model,
    checks_prs,
    checks_queue,
    checks_settings,
    checks_spend,
)
from ddra.admin.doctor.db_read import one_line, open_read_only, schema_note
from ddra.admin.doctor.facts import KEY_HINT, LOCAL_ERRORS, Facts, read_github
from ddra.admin.doctor.github_read import AppReader, Reader
from ddra.admin.doctor.key_check import check_key
from ddra.admin.doctor.result import Line, as_json, exit_code, text, warn
from ddra.app.runtime_factory import app_key
from ddra.core import repo_settings_file
from ddra.core.config import CONFIG_DIR, Settings
from ddra.core.repo_settings import RepoPolicy
from ddra.core.repo_settings_file import RepoSettingsError
from ddra.github.errors import GitHubError
from ddra.storage.db import Conn

Check = Callable[[Facts], Line]
CHECKS: tuple[Check, ...] = (
    checks_app.installed,
    checks_app.permissions,
    checks_app.status_check,
    checks_app.events,
    checks_app.repo_access,
    checks_settings.allowlist,
    checks_settings.allowlist_case,
    checks_lockfile.lockfile,
    checks_settings.push_policy,
    checks_settings.approvers,
    checks_model.model,
    checks_spend.caps,
    checks_queue.queue,
    checks_prs.bump_prs,
)
CHECK_IDS = frozenset(c.__name__ for c in CHECKS)  # each check's Line.check is its function's name
REPO = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9._-]{1,100}")


def load_policy(settings: Settings) -> tuple[RepoPolicy | None, str]:
    try:
        return repo_settings_file.from_settings(settings), ""
    except RepoSettingsError as exc:
        return None, str(exc)


def open_db(url: str) -> tuple[Conn | None, str]:
    try:
        return open_read_only(url), ""
    except psycopg.Error as exc:
        return None, one_line(exc, url)


def app_reader(settings: Settings, config_dir: Path = CONFIG_DIR) -> Reader:
    """The App as ddra-serve has it: DDRA_GITHUB_APP_ID and the key (file, or the Keychain). With no App in the
    settings, the older ~/.config/ddra/app.json and app.pem, as ddra-live reads them (live/github_app.py)."""
    if settings.github_app_id is not None:
        if settings.github_private_key_path is None and settings.github_private_key is None:
            raise SystemExit("ddra-admin doctor: set DDRA_GITHUB_PRIVATE_KEY_PATH with DDRA_GITHUB_APP_ID")
        return AppReader(settings.github_app_id, app_key(settings), settings.github_api_url)
    legacy = config_dir / "app.json"
    if not legacy.is_file():
        raise SystemExit("ddra-admin doctor: no GitHub App configured: set DDRA_GITHUB_APP_ID and the App key")
    app_id = int(json.loads(legacy.read_text())["id"])
    return AppReader(app_id, config_dir / "app.pem", settings.github_api_url)


def gather(
    repo: str,
    settings: Settings,
    reader: Reader,
    *,
    policy: Callable[[Settings], tuple[RepoPolicy | None, str]] = load_policy,
    db: Callable[[str], tuple[Conn | None, str]] = open_db,
) -> Facts:
    loaded, policy_error = policy(settings)
    installation, install_error, repository, repo_error = read_github(reader, repo)
    conn, db_error = db(settings.database_url)
    note = schema_note(conn, settings.database_url) if conn is not None else ""
    return Facts(
        repo=repo,
        settings=settings,
        policy=loaded,
        policy_error=policy_error,
        reader=reader,
        installation=installation,
        install_error=install_error,
        repository=repository,
        repo_error=repo_error,
        db=conn,
        db_error=db_error,
        schema_note=note,
    )


def check_all(facts: Facts) -> list[Line]:
    lines: list[Line] = []
    for check in CHECKS:
        try:
            lines.append(check(facts))
        except GitHubError as exc:  # a read that failed half-way: say so, go on with the rest
            lines.append(warn(check.__name__, f"not read from GitHub: {exc}", "run doctor again"))
        except LOCAL_ERRORS as exc:  # the App key went missing or unreadable half-way
            lines.append(warn(check.__name__, f"not read: {type(exc).__name__}: {exc}", KEY_HINT))
    return lines


def main(
    repo: str,
    *,
    as_json_output: bool,
    settings: Settings,
    out: TextIO,
    ask_anthropic: bool = False,
    reader: Callable[[Settings], Reader] = app_reader,
    policy: Callable[[Settings], tuple[RepoPolicy | None, str]] = load_policy,
    db: Callable[[str], tuple[Conn | None, str]] = open_db,
    key: Callable[[Settings], Line] = check_key,
) -> int:
    """`ask_anthropic` (--check-key): one more line, from one free request (doctor/key_check.py)."""
    if not REPO.fullmatch(repo) or repo.split("/")[1] in (".", ".."):
        out.write(f"ddra-admin doctor: expected owner/name, not {repo!r}\n")
        return 2
    facts = gather(repo, settings, reader(settings), policy=policy, db=db)
    try:
        lines = check_all(facts)
    finally:
        if facts.db is not None:
            facts.db.close()
    if ask_anthropic:
        lines.append(key(settings))
    out.write(as_json(facts.name, lines) if as_json_output else text(facts.name, lines))
    return exit_code(lines)
