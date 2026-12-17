"""Daily caps per installation and per repo: one installation cannot spend another's cap, a repo moved or renamed
later moves no spend, and the service's cap over all runs still applies on top (storage/spend_scope.py)."""

from pathlib import Path
from typing import Any

import pytest

from ddra.core.repo_settings import InstallationEntry, RepoEntry, RepoPolicy
from ddra.pricing import load_prices
from ddra.storage import runs, spend
from ddra.storage.db import Conn
from ddra.storage.spend_scope import Cap, committed
from ddra.workflows import reserve_steps, round_steps, runtime
from tests.helpers import db_url

pytestmark = pytest.mark.integration
ACME, OTHER = 7, 9  # installation ids


def _run(conn: Conn, repo: str, installation: int | None, pr: int = 1) -> str:
    run = runs.create(conn, repo=repo, pr_number=pr, head_sha="h", base_sha="b")
    assert run is not None
    if installation is not None:
        runs.record_installation(conn, run.run_id, installation)
    conn.commit()
    return run.run_id


def _paid(conn: Conn, run_id: str, usd: float) -> None:
    conn.execute(
        "INSERT INTO usage_records (call_key, request_id, run_id, model, input_tokens, output_tokens, usd,"
        " pricing_version) VALUES (%s, %s, %s, 'm', 0, 0, %s, 'v')",
        (f"{run_id}:paid", f"req-{run_id}-{usd}", run_id, usd),
    )
    conn.commit()


def _install(installation: int, usd: float = 1.0) -> Cap:
    return Cap("installation", usd, str(installation))


def test_one_installation_cannot_spend_anothers_cap(conn: Conn) -> None:
    a, b = _run(conn, "acme/widget", ACME), _run(conn, "other/tool", OTHER)
    _paid(conn, a, 0.9)  # acme has 0.10 left of its 1.00
    assert not spend.reserve(conn, call_key=f"{a}:1:1", run_id=a, usd=0.2, caps=(_install(ACME),)).allowed
    assert spend.reserve(conn, call_key=f"{b}:1:1", run_id=b, usd=0.2, caps=(_install(OTHER),)).allowed
    assert committed(conn, _install(OTHER)) == pytest.approx(0.2)
    assert committed(conn, _install(ACME)) == pytest.approx(0.9)


def test_the_service_cap_still_applies_on_top(conn: Conn) -> None:
    a, b = _run(conn, "acme/widget", ACME), _run(conn, "other/tool", OTHER)
    _paid(conn, a, 0.9)
    caps = (Cap("all", 1.0), _install(OTHER))
    got = spend.reserve(conn, call_key=f"{b}:1:1", run_id=b, usd=0.2, caps=caps)
    assert not got.allowed
    assert got.cap == Cap("all", 1.0)  # all runs together: 0.9 + 0.2 > 1.0
    assert got.seen == pytest.approx(0.9)


def test_a_repo_moved_to_another_account_moves_no_spend(conn: Conn) -> None:
    """The run's installation is recorded once; the name or a later lookup never moves it."""
    old = _run(conn, "acme/widget", ACME)
    _paid(conn, old, 0.6)
    assert runs.record_installation(conn, old, OTHER) == ACME  # a later round after the move: kept
    conn.commit()
    # The repo now lives under the other account, renamed; its new run is that installation's.
    new = _run(conn, "other/widget-renamed", OTHER, pr=2)
    _paid(conn, new, 0.1)
    assert committed(conn, _install(ACME)) == pytest.approx(0.6)
    assert committed(conn, _install(OTHER)) == pytest.approx(0.1)
    assert committed(conn, Cap("repo", 1.0, "acme/widget")) == pytest.approx(0.6)
    assert committed(conn, Cap("repo", 1.0, "other/widget-renamed")) == pytest.approx(0.1)


def test_a_repo_with_the_same_owner_name_in_another_installation_is_apart(conn: Conn) -> None:
    """Scopes are by installation id, never by the owner part of the name."""
    a = _run(conn, "acme/widget", ACME)
    b = _run(conn, "acme/tool", OTHER)
    _paid(conn, a, 0.5)
    assert committed(conn, _install(OTHER)) == 0.0
    assert spend.reserve(conn, call_key=f"{b}:1:1", run_id=b, usd=0.9, caps=(_install(OTHER),)).allowed


def test_a_repo_cap_counts_only_that_repo(conn: Conn) -> None:
    widget, docs = _run(conn, "acme/widget", ACME), _run(conn, "Acme/Docs", ACME)
    _paid(conn, widget, 0.5)
    caps = (Cap("repo", 0.6, "acme/docs"), _install(ACME, 2.0))
    assert spend.reserve(conn, call_key=f"{docs}:1:1", run_id=docs, usd=0.5, caps=caps).allowed
    refused = spend.reserve(conn, call_key=f"{docs}:1:2", run_id=docs, usd=0.5, caps=caps)
    assert refused.cap == Cap("repo", 0.6, "acme/docs")  # its own reservation, not widget's spend
    assert committed(conn, _install(ACME, 2.0)) == pytest.approx(1.0)  # both repos, one installation


class Priced:
    model = "claude-sonnet-5-5"
    max_tokens = 16_000

    def count_input_tokens(self, **_: Any) -> int:
        return 1_000

    def complete(self, **_: Any) -> Any:
        raise AssertionError


def test_the_reservation_step_takes_the_caps_from_the_repo_settings(conn: Conn, tmp_path: Path) -> None:
    a, b = _run(conn, "acme/widget", ACME), _run(conn, "other/tool", OTHER)
    policy = RepoPolicy(
        repos={"acme/widget": RepoEntry(), "other/tool": RepoEntry()},
        installations={str(ACME): InstallationEntry(daily_budget_usd=0.5)},
    )
    runtime.configure(runtime.Runtime(Priced(), load_prices(), db_url(conn), work_dir=tmp_path, repo_policy=policy))
    _paid(conn, a, 0.45)
    step = reserve_steps.reserve_call_step.__wrapped__.__wrapped__  # type: ignore[attr-defined]
    msgs = [{"role": "user", "content": "x"}]
    refused = step(msgs, a, f"{a}:1:1", 100.0, "acme/widget", ACME)
    assert (refused["allowed"], refused["cap_label"], refused["day_cap"]) == (False, f"installation {ACME}", 0.5)
    assert step(msgs, b, f"{b}:1:1", 100.0, "other/tool", OTHER)["allowed"]  # no cap for OTHER


def test_the_round_records_the_installation_github_names_once(conn: Conn, tmp_path: Path) -> None:
    run = _run(conn, "acme/widget", None)
    asked: list[str] = []

    def installation_of(repo: str) -> int:
        asked.append(repo)
        return ACME if len(asked) == 1 else OTHER  # the repo moves after the round began

    rt = runtime.Runtime(Priced(), load_prices(), db_url(conn), work_dir=tmp_path, installation_of=installation_of)
    runtime.configure(rt)
    begin = round_steps.begin_round_step.__wrapped__.__wrapped__  # type: ignore[attr-defined]
    assert begin(run, None, None)["installation_id"] == ACME
    assert begin(run, None, None)["installation_id"] == ACME  # a later round of the same run keeps it
    assert asked == ["acme/widget", "acme/widget"]
    conn.rollback()
    row = conn.execute("SELECT installation_id FROM repair_runs WHERE run_id = %s", (run,)).fetchone()
    assert row == (ACME,)
