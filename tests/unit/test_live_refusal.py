"""R1-02(a): ddra-live applies the router's own rule, so a fork PR or a human's PR is refused before any run."""

from typing import Any

import pytest

from ddra.core import keychain
from ddra.core.config import Settings
from ddra.github.event_router import refusal
from ddra.live import run_pr

REPO = "acme/widget"


def _pull(author: str = "dependabot[bot]", head_repo: str = REPO) -> dict[str, Any]:
    return {
        "number": 7,
        "user": {"login": author},
        "head": {"sha": "h", "ref": "release", "repo": {"full_name": head_repo}},
        "base": {"sha": "b"},
    }


def test_refusal_names_the_reason() -> None:
    assert refusal(REPO, _pull()) is None
    assert refusal(REPO, _pull(author="renovate[bot]")) is None
    assert refusal(REPO, _pull(author="mallory")) == "author mallory is not an update bot"
    assert refusal(REPO, _pull(head_repo="mallory/widget")) == "head branch is in a fork"
    assert refusal(REPO, {"user": None, "head": {"repo": None}}) is not None  # a deleted fork has no head repo


class _GitHub:
    def __init__(self, pull: dict[str, Any]) -> None:
        self.pull = pull

    def get(self, path: str) -> dict[str, Any]:
        assert path == f"/repos/{REPO}/pulls/7"
        return self.pull


class _Runtime:
    def __init__(self, pull: dict[str, Any]) -> None:
        self._gh = _GitHub(pull)

    def github(self, repo: str) -> _GitHub:
        return self._gh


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
