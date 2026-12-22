"""Our own check never counts as CI: told by the App's id and its name, in every reader of check runs."""

from typing import Any

import pytest

from ddra.bench.real.mined.yield_screens import bump_failure_not_test
from ddra.core.states import State
from ddra.github.client import GitHubClient
from ddra.github.event_router import route
from ddra.github.observe import ci_status
from ddra.github.own_checks import NAME
from ddra.shadow import failed_tests, filters
from ddra.status_check import api, view
from ddra.workflows import github_steps, runtime
from scripts.live_bc.reads import check_conclusions
from tests.fakes import FakeGitHub
from tests.fakes.ci_state import CI_APP, OWN_APP

REPO = "acme/widget"
PR = f"https://github.com/{REPO}/pull/1"


@pytest.fixture
def fake() -> FakeGitHub:
    gh = FakeGitHub()
    gh.seed_pr(REPO)
    gh.repo().check_runs.clear()  # no CI unless the test adds some
    return gh


def _sha(fake: FakeGitHub) -> str:
    return fake.repo().pulls[1].head_sha


def _ours(fake: FakeGitHub, state: State) -> None:
    api.create(GitHubClient(fake.client()), REPO, _sha(fake), "run", view.of_state(state, None, PR, None))


def _state(fake: FakeGitHub) -> str:
    return ci_status(GitHubClient(fake.client()), REPO, _sha(fake), OWN_APP)["state"]


@pytest.mark.parametrize("state", [State.RECEIVED, State.AWAITING_CI, State.NEEDS_HUMAN])
def test_only_our_check_is_still_no_ci(fake: FakeGitHub, state: State) -> None:
    _ours(fake, state)
    assert _state(fake) == "none"


def test_our_open_check_does_not_keep_green_ci_pending(fake: FakeGitHub) -> None:
    _ours(fake, State.AWAITING_CI)
    fake.add_check_run(_sha(fake), "test")
    assert _state(fake) == "success"


def test_our_check_that_github_marked_stale_is_not_a_failure(fake: FakeGitHub) -> None:
    _ours(fake, State.AWAITING_REVIEW)
    own = fake.repo().check_runs[_sha(fake)][0]
    own.status, own.conclusion = "completed", "stale"  # GitHub does this to a check open for 14 days
    fake.add_check_run(_sha(fake), "test")
    assert _state(fake) == "success"


def test_another_app_with_our_checks_name_is_ci(fake: FakeGitHub) -> None:
    fake.add_check_run(_sha(fake), NAME, conclusion="failure")
    assert _state(fake) == "failure"


def test_another_check_of_our_app_is_ci(fake: FakeGitHub) -> None:
    """The App may be shared with a tool that posts CI: its red check must not be left out."""
    _ours(fake, State.AWAITING_CI)
    fake.add_check_run(_sha(fake), "lint")
    fake.add_check_run(_sha(fake), "unit tests", conclusion="failure").app_id = OWN_APP
    assert ci_status(GitHubClient(fake.client()), REPO, _sha(fake), OWN_APP) == {
        "state": "failure",
        "failing": ["unit tests"],
    }


def test_the_workflows_ci_step_passes_the_app_id(fake: FakeGitHub, monkeypatch: pytest.MonkeyPatch) -> None:
    _ours(fake, State.AWAITING_CI)
    rt = runtime.Runtime(
        provider=None,  # type: ignore[arg-type]
        prices=None,  # type: ignore[arg-type]
        database_url="",
        github=lambda _repo: GitHubClient(fake.client()),
        app_id=OWN_APP,
    )
    monkeypatch.setattr(runtime, "_current", rt)
    assert github_steps.ci_step.__wrapped__(REPO, _sha(fake))["state"] == "none"  # type: ignore[attr-defined]


@pytest.mark.parametrize("action", ["created", "completed", "requested", "rerequested", "requested_action"])
def test_webhooks_about_our_check_wake_nothing(action: str) -> None:
    def routed(event: str, app: int, **body: Any) -> str:
        payload = {"action": action, event: {"app": {"id": app}} | body, "repository": {"full_name": REPO}}
        return route(event, payload, own_app=OWN_APP).action

    suite = {"check_suite": {"app": {"id": OWN_APP}}}  # GitHub puts the suite in every check_run payload
    assert routed("check_run", OWN_APP, name=NAME, **suite) == "ignore"
    assert routed("check_run", OWN_APP, name="unit tests", **suite) == "wake_run"
    assert routed("check_run", CI_APP, name=NAME) == "wake_run"
    assert routed("check_suite", OWN_APP) == "ignore"  # a suite has no name
    assert routed("check_suite", CI_APP) == "wake_run"


@pytest.mark.parametrize("state", list(State))
def test_shadow_and_mining_answers_do_not_change_with_our_check(fake: FakeGitHub, state: State) -> None:
    """They read failed conclusions only, and ddra writes none: no App id is needed there."""
    fake.add_check_run(_sha(fake), "unit test", conclusion="failure")
    client = GitHubClient(fake.client())

    def answers() -> list[object]:
        runs = client.get(f"/repos/{REPO}/commits/{_sha(fake)}/check-runs")
        return [
            failed_tests.failed_names(runs),
            failed_tests.no_failed_test_job(runs),
            filters.failing_checks(runs),
            bump_failure_not_test(runs),
        ]

    before = answers()
    _ours(fake, state)
    assert answers() == before


def test_the_live_scripts_leave_our_check_out(fake: FakeGitHub) -> None:
    _ours(fake, State.AWAITING_CI)
    fake.add_check_run(_sha(fake), "test")
    fake.add_check_run(_sha(fake), "shared").app_id = OWN_APP
    found = check_conclusions(GitHubClient(fake.client()), REPO, _sha(fake), OWN_APP)
    assert [c["name"] for c in found] == ["test", "shared"]
