"""R1-02(a): ddra-live applies the router's own rule, so a fork PR or a human's PR is refused before any run."""

from typing import Any

import pytest

from ddra.core import keychain
from ddra.core.config import Settings
from ddra.core.repo_settings import RepoEntry, RepoPolicy
from ddra.core.update_bots import DEFAULT_UPDATE_BOTS
from ddra.github.event_router import refusal
from ddra.live import run_pr

REPO = "acme/widget"


def _pull(author: str = "dependabot[bot]", head_repo: str = REPO) -> dict[str, Any]:
    return {
        "number": 7,
        "user": {"login": author, "type": "Bot" if author.endswith("[bot]") else "User"},
        "head": {"sha": "h", "ref": "release", "repo": {"full_name": head_repo}},
        "base": {"sha": "b", "ref": "main"},
    }


def test_refusal_names_the_reason() -> None:
    assert refusal(REPO, _pull(), DEFAULT_UPDATE_BOTS) is None
    assert refusal(REPO, _pull(author="renovate[bot]"), DEFAULT_UPDATE_BOTS) is None
    assert refusal(REPO, _pull(author="mallory"), DEFAULT_UPDATE_BOTS) == "author mallory is not an update bot"
    assert refusal(REPO, _pull(head_repo="mallory/widget"), DEFAULT_UPDATE_BOTS) == "head branch is in a fork"
    assert (
        refusal(REPO, {"user": None, "head": {"repo": None}}, DEFAULT_UPDATE_BOTS) is not None
    )  # a deleted fork has no head repo


class _GitHub:
    def __init__(self, pull: dict[str, Any]) -> None:
        self.pull = pull

    def get(self, path: str) -> dict[str, Any]:
        assert path == f"/repos/{REPO}/pulls/7"
        return self.pull


class _Runtime:
    def __init__(self, pull: dict[str, Any]) -> None:
        self._gh = _GitHub(pull)
        self.repo_policy = RepoPolicy.from_repo_list((REPO,), "approve_first")

    def github(self, repo: str) -> _GitHub:
        return self._gh

    def update_bots_for(self, repo: str) -> frozenset[str]:
        return self.repo_policy.update_bots(repo)


@pytest.mark.parametrize(("pull", "why"), [(_pull(head_repo="mallory/widget"), "fork"), (_pull("alice"), "alice")])
def test_ddra_live_refuses_before_creating_a_run(
    monkeypatch: pytest.MonkeyPatch, pull: dict[str, Any], why: str
) -> None:
    monkeypatch.setattr(run_pr, "Settings", lambda: Settings(_env_file=None))  # type: ignore[call-arg]
    monkeypatch.setattr(keychain, "apply", lambda s: s)
    monkeypatch.setattr(run_pr, "live_runtime", lambda *a, **k: _Runtime(pull))

    def no_db(*_a: object, **_k: object) -> None:
        raise AssertionError("ddra-live must refuse before it opens the database")

    monkeypatch.setattr(run_pr, "connect", no_db)
    with pytest.raises(SystemExit, match=why):
        run_pr.main([REPO, "7", "--database-url", "postgresql://unused/x"])


@pytest.mark.parametrize(
    ("pull", "code"),
    [(_pull(), None), (_pull(head_repo="mallory/widget"), "fork_pr"), (_pull(author="mallory"), "not_a_bump_pr")],
)
def test_load_pr_step_carries_the_refusal(
    monkeypatch: pytest.MonkeyPatch, pull: dict[str, Any], code: str | None
) -> None:
    """R1-02(b): the durable run checks the same rule when it loads its PR (pr_workflow ends it on `refused`)."""
    import inspect
    from types import SimpleNamespace

    from ddra.workflows import checkout_steps, runtime

    run = SimpleNamespace(repo=REPO, pr_number=7, initial_head_sha="h")
    monkeypatch.setattr(checkout_steps, "with_db", lambda url, block: run)
    monkeypatch.setattr(
        runtime,
        "current",
        lambda: SimpleNamespace(
            database_url="x", github=lambda repo: _GitHub(pull), update_bots_for=lambda repo: DEFAULT_UPDATE_BOTS
        ),
    )
    loaded = inspect.unwrap(checkout_steps.load_pr_step)("r1")
    assert loaded["refused"] == code


@pytest.mark.parametrize(("extra", "outcome"), [(["acme-updates[bot]"], "took it"), (None, "not an update bot")])
def test_ddra_live_takes_the_bots_its_settings_list(
    monkeypatch: pytest.MonkeyPatch, extra: list[str] | None, outcome: str
) -> None:
    rt = _Runtime(_pull("acme-updates[bot]"))
    rt.repo_policy = RepoPolicy(repos={REPO: RepoEntry(extra_update_bots=extra)}, names=(REPO,))
    monkeypatch.setattr(run_pr, "Settings", lambda: Settings(_env_file=None))  # type: ignore[call-arg]
    monkeypatch.setattr(keychain, "apply", lambda s: s)
    monkeypatch.setattr(run_pr, "live_runtime", lambda *a, **k: rt)

    def reached(*_a: object, **_k: object) -> None:
        raise SystemExit("took it")

    monkeypatch.setattr(run_pr, "connect", reached)
    with pytest.raises(SystemExit, match=outcome):
        run_pr.main([REPO, "7", "--database-url", "postgresql://unused/x"])


def test_ddra_live_checks_the_app_it_runs_as_against_the_list(monkeypatch: pytest.MonkeyPatch) -> None:
    """The App comes from an older app.json here, so only live_runtime knows its login."""
    policy = RepoPolicy(repos={REPO: RepoEntry(extra_update_bots=["old-app[bot]"])}, names=(REPO,))
    monkeypatch.setattr("ddra.live.repo_gate.load", lambda _s: policy)
    monkeypatch.setattr(run_pr, "app_from", lambda _s: (None, None, "old-app[bot]"))
    cfg = Settings(_env_file=None)  # type: ignore[call-arg]
    with pytest.raises(SystemExit, match="this service's own App"):
        run_pr.live_runtime(cfg, model="m", database_url="postgresql://unused", poll_s=1.0)


def test_ddra_live_takes_the_run_out_of_the_queue_before_it_starts_it(monkeypatch: pytest.MonkeyPatch) -> None:
    """A run ddra-serve created waiting must count as doing work once ddra-live starts it (storage/admission.py)."""
    from contextlib import nullcontext
    from types import SimpleNamespace

    from ddra.storage import admission, runs
    from ddra.workflows import runtime

    monkeypatch.setattr(run_pr, "Settings", lambda: Settings(_env_file=None))  # type: ignore[call-arg]
    monkeypatch.setattr(keychain, "apply", lambda s: s)
    monkeypatch.setattr(run_pr, "live_runtime", lambda *a, **k: _Runtime(_pull()))
    calls: list[str] = []
    conn = SimpleNamespace(commit=lambda: calls.append("commit"))
    monkeypatch.setattr(run_pr, "connect", lambda url: nullcontext(conn))
    monkeypatch.setattr(run_pr, "migrate", lambda c: None)
    monkeypatch.setattr(runs, "active_for", lambda c, repo, pr: SimpleNamespace(run_id="r1"))
    monkeypatch.setattr(admission, "take", lambda c, run_id: calls.append(f"take {run_id}"))

    def start_here(_rt: object) -> None:  # runtime.configure comes right before DBOS starts the workflow
        calls.append("start")
        raise SystemExit("stop here")

    monkeypatch.setattr(runtime, "configure", start_here)
    with pytest.raises(SystemExit, match="stop here"):
        run_pr.main([REPO, "7", "--database-url", "postgresql://unused/x"])
    assert calls == ["commit", "take r1", "start"]


def test_ddra_live_serves_a_repo_listed_in_another_case_under_github_s_spelling(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Listed and typed as Acme/Widget, GitHub's acme/widget: not refused as a fork, and the run is looked up and
    made under acme/widget, the spelling a webhook for the PR carries (one run id per PR)."""
    from contextlib import nullcontext
    from types import SimpleNamespace

    from ddra.storage import runs

    typed = "Acme/Widget"
    github_repo = {"full_name": REPO, "id": 41}
    pull = {**_pull(), "head": {"sha": "h", "ref": "b", "repo": github_repo}, "base": {"sha": "b", "repo": github_repo}}

    class Runtime:
        repo_policy = RepoPolicy.from_repo_list((typed,), "approve_first")

        def github(self, repo: str) -> SimpleNamespace:
            return SimpleNamespace(get=lambda path: pull)

        def update_bots_for(self, repo: str) -> frozenset[str]:
            return self.repo_policy.update_bots(repo)

    monkeypatch.setattr(run_pr, "Settings", lambda: Settings(_env_file=None))  # type: ignore[call-arg]
    monkeypatch.setattr(keychain, "apply", lambda s: s)
    monkeypatch.setattr(run_pr, "live_runtime", lambda *a, **k: Runtime())
    monkeypatch.setattr(run_pr, "connect", lambda url: nullcontext(SimpleNamespace()))
    monkeypatch.setattr(run_pr, "migrate", lambda c: None)
    names: list[str] = []
    monkeypatch.setattr(runs, "active_for", lambda c, repo, pr: names.append(repo))

    def create(c: object, **kw: object) -> None:
        names.append(str(kw["repo"]))
        raise SystemExit("stop here")

    monkeypatch.setattr(runs, "create", create)
    with pytest.raises(SystemExit, match="stop here"):
        run_pr.main([typed, "7", "--database-url", "postgresql://unused/x"])
    assert names == [REPO, REPO]
