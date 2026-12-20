"""ddra-live reads the repo list and per-repo settings as ddra-serve does (live/repo_gate.py).

An unlisted repo is refused before any GitHub call, database or model use; with no list at all ddra-live refuses to
start. A listed repo gets its approvers, push policy, per-repo cap and per-account cap, and the run's account comes
from the same lookup as the token, so the per-account cap can be recorded.
"""

from pathlib import Path
from typing import Any

import pytest
from pydantic import SecretStr

from ddra.core import keychain
from ddra.core.config import Settings
from ddra.live import repo_gate, run_pr
from ddra.storage.spend_scope import Cap

REPO = "acme/widget"
ACCOUNT = 4242
WANDA = 583
SETTINGS_FILE = f"""\
version = 1

[accounts."{ACCOUNT}"]
daily_budget_usd = 5.0

[repos."Acme/Widget"]
push_policy = "auto"
daily_budget_usd = 2.0
approvers = [{{ login = "Wanda", id = {WANDA} }}]

[repos."acme/docs"]
"""


class _NoGitHub:
    def get(self, path: str) -> Any:
        raise AssertionError(f"ddra-live must refuse before any GitHub call ({path})")


@pytest.fixture
def app(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """A fake App: records the repos a client is asked for; every repo's account is ACCOUNT. No model client."""
    asked: list[str] = []

    def for_repo(repo: str) -> _NoGitHub:
        asked.append(repo)
        return _NoGitHub()

    monkeypatch.setattr("ddra.live.github_app.app_access", lambda *a: (for_repo, lambda _r: ACCOUNT), raising=False)
    monkeypatch.setattr("ddra.live.github_app.repo_clients", lambda *a: for_repo, raising=False)  # before 0.3.1
    monkeypatch.setattr(run_pr, "make_client", lambda **_k: object())
    return asked


def _settings(tmp_path: Path, **extra: Any) -> Settings:
    pem = tmp_path / "app.pem"
    pem.write_text("not a key")
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        github_app_id=1,
        github_app_slug="ddra-app",
        github_private_key_path=pem,
        anthropic_api_key=SecretStr("sk-test-not-a-real-key"),
        database_url="postgresql://unused",
        work_dir=tmp_path,
        **extra,
    )


def _settings_file(tmp_path: Path) -> Path:
    folder = tmp_path / "etc"
    folder.mkdir(mode=0o755, parents=True)
    path = folder / "repos.toml"
    path.write_text(SETTINGS_FILE)
    path.chmod(0o644)
    return path


def _with_file(tmp_path: Path, **extra: Any) -> Settings:
    # The test's own user owns the file: the one-Mac override accepts that (core/repo_settings_file.py).
    return _settings(tmp_path, repo_settings=_settings_file(tmp_path), repo_settings_self_owned=True, **extra)


def _live(settings: Settings) -> Any:
    return run_pr.live_runtime(settings, model="m", database_url="postgresql://unused", poll_s=1.0)


def _main(monkeypatch: pytest.MonkeyPatch, settings: Settings, repo: str) -> None:
    monkeypatch.setattr(run_pr, "Settings", lambda: settings)
    monkeypatch.setattr(keychain, "apply", lambda s: s)

    def never(*_a: object, **_k: object) -> None:
        raise AssertionError("ddra-live must refuse before it opens the database or starts DBOS")

    monkeypatch.setattr(run_pr, "connect", never)
    monkeypatch.setattr(run_pr, "DBOS", never)
    run_pr.main([repo, "7", "--database-url", "postgresql://unused/x"])


def test_with_no_list_ddra_live_refuses_to_start(tmp_path: Path, app: list[str]) -> None:
    with pytest.raises(SystemExit, match="no repositories are listed"):
        _live(_settings(tmp_path))
    assert app == []


def test_no_list_is_refused_by_main_before_any_github_call(
    tmp_path: Path, app: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(SystemExit, match="DDRA_REPOS"):
        _main(monkeypatch, _settings(tmp_path), REPO)
    assert app == []


@pytest.mark.parametrize("source", ["repos", "file"])
def test_an_unlisted_repo_is_refused_before_any_github_call(
    tmp_path: Path, app: list[str], monkeypatch: pytest.MonkeyPatch, source: str
) -> None:
    settings = _settings(tmp_path, repos=REPO) if source == "repos" else _with_file(tmp_path)
    with pytest.raises(SystemExit, match="mallory/widget is not listed in"):
        _main(monkeypatch, settings, "mallory/widget")
    assert app == []  # no client asked for, so no token minted and no GitHub call


def test_a_listed_repo_passes_the_gate(tmp_path: Path, app: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    """The gate lets a listed repo (any case) through to the PR read; the fake GitHub then stops it."""
    with pytest.raises(AssertionError, match="before any GitHub call"):
        _main(monkeypatch, _settings(tmp_path, repos=REPO), "Acme/Widget")
    assert app == ["Acme/Widget"]


def test_the_repos_approvers_are_honoured(tmp_path: Path, app: list[str]) -> None:
    rt = _live(_with_file(tmp_path))
    assert rt.approvers_for("acme/widget") == frozenset({WANDA})  # not "any writer" (None)
    assert rt.approvers_for("acme/docs") is None  # no list for this repo: any writer, as in ddra-serve


def test_the_per_repo_and_per_account_caps_apply(tmp_path: Path, app: list[str]) -> None:
    rt = _live(_with_file(tmp_path, budget_usd_per_day=10.0))
    assert rt.spend_caps_for(REPO, ACCOUNT) == (
        Cap("all", 10.0),
        Cap("account", 5.0, str(ACCOUNT)),
        Cap("repo", 2.0, REPO),
    )


def test_the_push_policy_comes_from_the_repo_settings(tmp_path: Path, app: list[str]) -> None:
    """The repo's own policy can only narrow the service-wide one, as in ddra-serve."""
    assert _live(_with_file(tmp_path, push_policy="auto")).push_policy_for(REPO) == "auto"
    assert _live(_with_file(tmp_path / "b", push_policy="auto")).push_policy_for("acme/docs") == "approve_first"
    assert _live(_with_file(tmp_path / "c")).push_policy_for(REPO) == "approve_first"


def test_the_runs_account_is_looked_up_for_the_account_cap(tmp_path: Path, app: list[str]) -> None:
    """round_steps records rt.account_of(repo) on the run; without it the account cap never applies."""
    assert _live(_settings(tmp_path, repos=REPO)).account_of(REPO) == ACCOUNT


def test_a_bad_settings_file_stops_ddra_live(tmp_path: Path, app: list[str]) -> None:
    path = _settings_file(tmp_path)
    path.write_text("version = 1\nrepos = {}\n")
    with pytest.raises(SystemExit, match=r"ddra-live: .*repos"):
        _live(_settings(tmp_path, repo_settings=path, repo_settings_self_owned=True))


def test_no_settings_at_all_is_a_refusal() -> None:
    assert repo_gate.refusal(None, REPO) is not None
