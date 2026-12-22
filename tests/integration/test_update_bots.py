"""The operator's extra update bots through the built service (app/main.create_app): webhook deliveries and polls
start runs for a listed bot only; a list inside the repository is ignored; and a bot taken off the list gets no new
run from any path while its run in progress is still woken."""

from pathlib import Path
from typing import Any

import pytest

from ddra.agent.mock_provider import MockProvider
from ddra.agent.pricing import PriceTable
from ddra.app.main import create_app
from ddra.core.config import Settings
from ddra.core.repo_settings import RepoEntry, RepoPolicy
from ddra.core.states import State
from ddra.github.client import GitHubClient
from ddra.storage import inbox, runs
from ddra.storage.db import Conn
from ddra.storage.inbox_processor import drain
from ddra.workflows import runtime
from ddra.workflows.run_steps import create_successor
from tests.fakes import FakeGitHub
from tests.fakes.wire import user
from tests.helpers import PRICE_FILE, db_url
from tests.integration.test_poller import StubEngine

pytestmark = pytest.mark.integration
REPO, BOT = "acme/widget", "acme-updates[bot]"
LISTED = f'extra_update_bots = ["{BOT}"]'


def _payload(login: str = BOT, action: str = "opened", head: str = "h1", kind: str = "Bot") -> dict[str, Any]:
    return {
        "action": action,
        "repository": {"full_name": REPO},
        "pull_request": {
            "number": 3,
            "user": user(login) | {"type": kind},
            "head": {"sha": head, "repo": {"full_name": REPO}},
            "base": {"sha": "b1"},
        },
    }


def _service(conn: Conn, tmp_path: Path, gh: FakeGitHub, line: str) -> Any:
    folder = tmp_path / "etc"
    folder.mkdir(mode=0o755)
    path = folder / "repos.toml"
    path.write_text(f'version = 1\n[repos."{REPO}"]\n{line}\n')
    path.chmod(0o644)
    cfg = Settings(
        _env_file=None,  # type: ignore[call-arg]
        database_url=db_url(conn),
        ingest="poll",
        repo_settings=path,
        repo_settings_self_owned=True,
        poll_start_max_age_h=24 * 3650,
    )
    return create_app(
        cfg, engine=StubEngine(), sweeper=lambda _c: None, poll_clients=lambda _c: lambda _r: GitHubClient(gh.client())
    )


def _run_count(conn: Conn) -> int:
    rows = conn.execute("SELECT run_id FROM repair_runs").fetchall()
    conn.commit()
    return len(rows)


@pytest.mark.parametrize(
    ("line", "login", "kind", "expected"),
    [
        (LISTED, BOT, "Bot", 1),
        (LISTED, BOT, "User", 0),
        (LISTED, "alice", "User", 0),
        ("", BOT, "Bot", 0),
        ("", "dependabot[bot]", "Bot", 1),
    ],
)
def test_the_built_service_takes_a_delivery_only_from_a_listed_bot(
    conn: Conn, tmp_path: Path, line: str, login: str, kind: str, expected: int
) -> None:
    app = _service(conn, tmp_path, FakeGitHub(), line)
    inbox.store(conn, delivery_id="d-1", event="pull_request", payload=_payload(login, kind=kind))
    app.state.drainer.run_once()
    assert _run_count(conn) == expected


@pytest.mark.parametrize(("line", "expected"), [(LISTED, 1), ("", 0)])
def test_the_built_service_polls_a_listed_bots_pr_and_ignores_a_list_in_the_repo(
    conn: Conn, tmp_path: Path, line: str, expected: int
) -> None:
    """The base and the PR both hold files that list the bot; only the operator's file on the host counts."""
    inside = {
        "package.json": "{}",
        ".github/ddra.toml": f"{LISTED}\n",
        "repos.toml": f'version = 1\n[repos."{REPO}"]\n{LISTED}\n',
    }
    gh = FakeGitHub()
    gh.seed_pr(REPO, number=3, author=BOT, base_files=inside, head_files=inside)
    app = _service(conn, tmp_path, gh, line)
    app.state.poller.poll_once()
    app.state.drainer.run_once()
    assert _run_count(conn) == expected


@pytest.mark.parametrize("action", ["synchronize", "closed"])
def test_a_run_whose_bot_left_the_list_is_woken_and_no_new_one_starts(conn: Conn, action: str) -> None:
    run = runs.create(conn, repo=REPO, pr_number=3, head_sha="h1", base_sha="b1")
    assert run is not None
    conn.commit()
    inbox.store(conn, delivery_id="d-2", event="pull_request", payload=_payload(action=action, head="h2"))
    started: list[str] = []
    woken: list[str] = []
    done = drain(conn, started.append, woken.append)
    assert [d.action for d in done] == ["wake_run"]
    assert (started, woken, _run_count(conn)) == ([], [run.run_id], 1)


@pytest.mark.parametrize(("bots", "gets_one"), [([BOT], True), (None, False)])
def test_a_successor_is_made_only_while_the_bot_is_listed(
    conn: Conn, tmp_path: Path, bots: list[str] | None, gets_one: bool
) -> None:
    gh = FakeGitHub()
    head = gh.seed_pr(REPO, number=3, author=BOT).head_sha
    policy = RepoPolicy(repos={REPO: RepoEntry(extra_update_bots=bots)}, names=(REPO,))
    runtime.configure(
        runtime.Runtime(
            MockProvider([]),
            PriceTable.load(PRICE_FILE),
            db_url(conn),
            github=lambda _repo: GitHubClient(gh.client()),
            work_dir=tmp_path / "runs",
            repo_policy=policy,
        )
    )
    ended = runs.create(conn, repo=REPO, pr_number=3, head_sha="h-old", base_sha="b")
    assert ended is not None
    runs.transition(conn, ended.run_id, State.SUPERSEDED, reason="head_moved")
    conn.commit()
    made = create_successor(REPO, 3, ended.run_id)
    assert made == (runs.run_id_for(REPO, 3, head) if gets_one else None)
    settled = conn.execute(
        "SELECT count(*) FROM audit_events WHERE run_id = %s AND kind = %s", (ended.run_id, runs.SUCCESSOR_AUDIT)
    ).fetchone()
    assert settled == (1,)  # answered either way: the reaper does not ask again
