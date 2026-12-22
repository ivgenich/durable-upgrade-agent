"""The operator's extra update bots: the strict list in the settings file, and the one author rule every path uses."""

import inspect
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from ddra.admin import retry_check
from ddra.core import repo_settings_file
from ddra.core.config import Settings
from ddra.core.repo_settings import RepoPolicy, SettingsFile
from ddra.core.repo_settings_file import RepoSettingsError
from ddra.core.update_bots import DEFAULT_UPDATE_BOTS
from ddra.github.event_router import FORK, author_refusal, refusal, route
from ddra.github.poll_events import from_open_pulls
from ddra.live import repo_gate
from ddra.workflows import checkout_steps, runtime

REPO, OTHER = "acme/widget", "acme/docs"
BOT = "Acme-Updates[bot]"


def _policy(*bots: str) -> RepoPolicy:
    listed = {"extra_update_bots": list(bots)} if bots else {}
    parsed = SettingsFile.model_validate({"version": 1, "repos": {"Acme/Widget": listed, OTHER: {}}})
    return RepoPolicy.from_file(parsed, source="/etc/ddra/repos.toml")


def _pull(login: str = BOT, kind: str | None = "Bot", head_repo: str = REPO) -> dict[str, Any]:
    user = {"login": login} | ({"type": kind} if kind is not None else {})
    return {
        "number": 7,
        "id": 70,
        "user": user,
        "head": {"sha": "h1", "ref": "updates/x", "repo": {"full_name": head_repo}},
        "base": {"sha": "b1", "ref": "main"},
    }


def _event(pull: dict[str, Any], action: str = "opened", repo: str = REPO) -> dict[str, Any]:
    return {"action": action, "repository": {"full_name": repo}, "pull_request": pull}


def _load(tmp_path: Path, line: str, **settings: Any) -> RepoPolicy:
    folder = tmp_path / "etc"
    folder.mkdir(mode=0o755)
    path = folder / "repos.toml"
    path.write_text(f'version = 1\n[repos."{REPO}"]\n{line}\n')
    path.chmod(0o644)
    cfg = Settings(_env_file=None, repo_settings=path, repo_settings_self_owned=True, **settings)  # type: ignore[call-arg]
    return repo_settings_file.from_settings(cfg)


# ---- the list in the settings file


def test_a_listed_bot_adds_to_the_two_defaults_for_its_repo_only(tmp_path: Path) -> None:
    policy = _load(tmp_path, f'extra_update_bots = ["{BOT}"]')
    assert policy.update_bots("ACME/widget") == DEFAULT_UPDATE_BOTS | {"acme-updates[bot]"}
    assert policy.update_bots(OTHER) == DEFAULT_UPDATE_BOTS


def test_without_the_setting_nothing_changes(tmp_path: Path) -> None:
    assert _load(tmp_path, "").update_bots(REPO) == {"dependabot[bot]", "renovate[bot]"}
    assert RepoPolicy.from_repo_list((REPO,), "approve_first").update_bots(REPO) == DEFAULT_UPDATE_BOTS


@pytest.mark.parametrize(
    ("value", "error"),
    [
        ('["acme-updates"]', r"does not end in \[bot\]"),
        ('["acme-updates[BOT]"]', r"does not end in \[bot\]"),
        ('["alice"]', "never a person's"),
        ('[""]', "is empty"),
        ('["  "]', "is empty"),
        ('["[bot]"]', "is not a bot login"),
        ('[" acme[bot]"]', "white space"),
        ('["acme[bot]\\n"]', "white space"),
        ('["acme updates[bot]"]', "white space"),
        ('["acme/updates[bot]"]', "is not a bot login"),
        ('["*[bot]"]', "is not a bot login"),
        ('["acme[bot][bot]"]', "is not a bot login"),
        ('["\u0430cme[bot]"]', "is not a bot login"),  # a Cyrillic letter that looks like "a"
        ('["acme[bot]", "Acme[bot]"]', "listed twice"),
        ('["Dependabot[bot]"]', "always taken"),
        ("[]", "at least 1"),
        ('"acme[bot]"', "valid list"),
        ("[5]", "valid string"),
    ],
)
def test_a_bad_entry_stops_the_load(tmp_path: Path, value: str, error: str) -> None:
    with pytest.raises(RepoSettingsError, match=error) as caught:
        _load(tmp_path, f"extra_update_bots = {value}")
    assert f"repos.{REPO}.extra_update_bots" in str(caught.value)


def test_listing_the_services_own_app_is_refused(tmp_path: Path) -> None:
    with pytest.raises(RepoSettingsError, match="this service's own App"):
        _load(tmp_path, 'extra_update_bots = ["DDRA-app[bot]"]', github_app_slug="ddra-app")


def test_ddra_live_refuses_its_own_app_named_outside_the_settings() -> None:
    """An older ~/.config/ddra/app.json names the App, so the settings load cannot know its login."""
    repo_gate.refuse_own_app(_policy(BOT), "ddra-app[bot]")
    with pytest.raises(SystemExit, match="this service's own App"):
        repo_gate.refuse_own_app(_policy("ddra-app[bot]"), "ddra-app[bot]")


# ---- the author rule


@pytest.mark.parametrize("login", [BOT, "acme-updates[bot]", "dependabot[bot]", "renovate[bot]"])
def test_a_listed_bot_passes_whatever_the_case(login: str) -> None:
    assert author_refusal(_pull(login), _policy(BOT).update_bots(REPO)) is None


@pytest.mark.parametrize("kind", ["User", "Organization", "Mannequin", "bot", "", None])
@pytest.mark.parametrize("login", [BOT, "dependabot[bot]"])
def test_a_matching_login_that_is_not_a_bot_account_is_refused(login: str, kind: str | None) -> None:
    why = author_refusal(_pull(login, kind), _policy(BOT).update_bots(REPO))
    assert why == f"author {login} is not a bot account"


@pytest.mark.parametrize("login", ["acme-updates", "acme-updates[bot]x", "xacme-updates[bot]", "alice", ""])
def test_another_login_is_refused_even_as_a_bot(login: str) -> None:
    why = author_refusal(_pull(login), _policy(BOT).update_bots(REPO))
    assert why == f"author {login} is not an update bot"


def test_a_look_alike_letter_that_lower_cases_to_ascii_is_refused() -> None:
    fake = "\N{KELVIN SIGN}it[bot]"
    assert fake.lower() == "kit[bot]"
    assert author_refusal(_pull("Kit[bot]"), _policy("kit[bot]").update_bots(REPO)) is None
    assert author_refusal(_pull(fake), _policy("kit[bot]").update_bots(REPO)) is not None


def test_a_listed_bots_fork_pr_is_still_refused() -> None:
    assert refusal(REPO, _pull(head_repo="mallory/widget"), _policy(BOT).update_bots(REPO)) == FORK


# ---- the same answer on every path that has a pull request in hand


def _by_webhook(pull: dict[str, Any], policy: RepoPolicy) -> bool:
    return route("pull_request", _event(pull), bots_for=policy.update_bots).action == "start_run"


def _by_poll(pull: dict[str, Any], policy: RepoPolicy) -> bool:
    return bool(from_open_pulls(REPO, [pull], bots=policy.update_bots(REPO)))


def _by_retry(pull: dict[str, Any], policy: RepoPolicy) -> bool:
    run: Any = SimpleNamespace(repo=REPO)
    bots = policy.update_bots(REPO)
    return retry_check.from_pull(run, pull, our_commit=False, head_runs=0, bots=bots) is None


def _by_run_start(pull: dict[str, Any], policy: RepoPolicy) -> bool:
    """load_pr_step, with the real Runtime method."""
    unused: Any = None
    github: Any = lambda _repo: SimpleNamespace(get=lambda _path: pull)  # noqa: E731
    run = SimpleNamespace(repo=REPO, pr_number=7, initial_head_sha="h1")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(runtime, "_current", runtime.Runtime(unused, unused, "", github=github, repo_policy=policy))
        mp.setattr(checkout_steps, "with_db", lambda _url, _block: run)
        return inspect.unwrap(checkout_steps.load_pr_step)("r1")["refused"] is None


@pytest.mark.parametrize("path", [_by_webhook, _by_poll, _by_retry, _by_run_start])
def test_every_path_gives_the_same_answer(path: Any) -> None:
    listed, default = _policy(BOT), _policy()
    assert path(_pull(), listed)
    assert not path(_pull(), default)  # not listed for this repo
    assert not path(_pull(kind="User"), listed)
    assert not path(_pull("alice", "User"), listed)
    assert path(_pull("dependabot[bot]"), default)
    assert not path(_pull("dependabot[bot]", "User"), default)


def test_a_bot_listed_for_one_repo_is_not_taken_in_another() -> None:
    pull = _pull(head_repo=OTHER)
    assert route("pull_request", _event(pull, repo=OTHER), bots_for=_policy(BOT).update_bots).action == "ignore"


@pytest.mark.parametrize(("action", "wakes"), [("synchronize", True), ("closed", True), ("assigned", False)])
def test_a_refused_pr_may_only_wake_a_run_it_already_has(action: str, wakes: bool) -> None:
    decision = route("pull_request", _event(_pull(), action))
    assert (decision.action, decision.wake_active) == ("ignore", wakes)
