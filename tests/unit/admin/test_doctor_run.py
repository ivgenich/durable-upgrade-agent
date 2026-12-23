"""`ddra-admin doctor`: every check in order, OK/WARN/FAIL lines, --json, the exit code."""

import io
import json

import pytest

from ddra.admin import cli
from ddra.admin.doctor import run
from ddra.admin.doctor.reasons import REASONS
from ddra.core.config import Settings
from ddra.core.repo_settings import RepoPolicy
from tests.unit.admin.doctor_fakes import FakeGitHub, settings


def _main(gh: FakeGitHub, cfg: Settings, *, as_json: bool = False, repo: str = "acme/widget") -> tuple[int, str]:
    out = io.StringIO()
    code = run.main(
        repo,
        as_json_output=as_json,
        settings=cfg,
        out=out,
        reader=lambda _s: gh,
        policy=lambda s: (RepoPolicy.from_repo_list(s.repo_list, s.push_policy), ""),
        db=lambda _url: (None, "connection refused"),
    )
    return code, out.getvalue()


def test_a_ready_repo_exits_0_with_one_line_per_check() -> None:
    code, text = _main(FakeGitHub(), settings())
    assert code == 0
    lines = text.splitlines()
    assert lines[0] == "ddra-admin doctor Acme/Widget"
    for check in run.CHECK_IDS:
        assert any(line.split()[1:2] == [check] for line in lines if line[:4] in ("OK  ", "WARN", "FAIL")), check
    assert "Acme/Widget: would get runs" in text
    assert "/healthz" in text  # host checks are pointed elsewhere


def test_not_installed_exits_1() -> None:
    code, text = _main(FakeGitHub(install=None), settings())
    assert code == 1
    assert "FAIL  installed" in text
    assert "gets no run" in text


def test_unlisted_exits_1() -> None:
    code, _ = _main(FakeGitHub(), settings(repos="acme/other"))
    assert code == 1


def test_json_output() -> None:
    code, text = _main(FakeGitHub(install=None), settings(), as_json=True)
    body = json.loads(text)
    assert code == 1
    assert body["runs"] is False
    assert {c["check"] for c in body["checks"]} == run.CHECK_IDS
    assert {c["status"] for c in body["checks"]} <= {"OK", "WARN", "FAIL"}


def test_bad_repo_argument_exits_2() -> None:
    code, text = _main(FakeGitHub(), settings(), repo="not a repo")
    assert code == 2
    assert "owner/name" in text


def test_every_check_id_has_a_reason_or_is_a_plain_check() -> None:
    """The reason table only names checks that exist (the other direction is test_doctor_reasons)."""
    assert {e.check for e in REASONS.values()} - {"host"} <= run.CHECK_IDS


def test_admin_cli_dispatches_doctor(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, object] = {}

    def fake(repo: str, *, as_json_output: bool, settings: Settings, out: object, ask_anthropic: bool) -> int:
        seen.update(repo=repo, json=as_json_output, url=settings.database_url, ask=ask_anthropic)
        return 1

    monkeypatch.setattr(cli, "doctor", fake)
    code = cli.main(["--database-url", "postgresql://x/y", "doctor", "acme/widget", "--json"], settings=settings)
    assert code == 1
    assert seen == {"repo": "acme/widget", "json": True, "url": "postgresql://x/y", "ask": False}
    cli.main(["doctor", "acme/widget", "--check-key"], settings=settings)
    assert seen["ask"] is True


@pytest.mark.parametrize("repo", ["acme/.", "acme/.."])
def test_dot_names_are_refused(repo: str) -> None:
    code, _ = _main(FakeGitHub(), settings(), repo=repo)
    assert code == 2
