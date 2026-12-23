"""Doctor's caps line (spend faked here; the real query runs in tests/integration/test_doctor_read_only.py) and the
open bump PRs line."""

from datetime import UTC, datetime
from typing import Any, cast

import pytest

from ddra.admin.doctor import checks_prs, checks_spend
from ddra.agent.pricing import PriceTable
from ddra.agent.provider import Provider
from ddra.storage.db import Conn
from ddra.storage.spend_scope import Cap
from ddra.workflows.runtime import Runtime
from tests.unit.admin.doctor_fakes import ACCOUNT_ID, FakeGitHub, facts, policy_file, pull, settings


class _NoDb:
    def rollback(self) -> None:
        pass


DB = cast(Conn, _NoDb())


def _spent(monkeypatch: pytest.MonkeyPatch, by_kind: dict[str, float]) -> None:
    monkeypatch.setattr(checks_spend, "committed", lambda _conn, cap: by_kind.get(cap.kind, 0.0))


def test_caps_in_effect_are_all_account_and_repo() -> None:
    pol = policy_file({"Acme/Widget": {"daily_budget_usd": 3.0}}, {str(ACCOUNT_ID): {"daily_budget_usd": 5.0}})
    caps = checks_spend.caps_for(facts(policy=pol, cfg=settings(repos="")))
    assert caps == [Cap("all", 10.0), Cap("account", 5.0, str(ACCOUNT_ID)), Cap("repo", 3.0, "acme/widget")]


def test_no_daily_budget_fails() -> None:
    line = checks_spend.caps(facts(cfg=settings(budget_usd_per_day=None)))
    assert line.status == "FAIL"
    assert "service's own user" in line.fix


def test_caps_without_database_warn_and_list_the_caps() -> None:
    line = checks_spend.caps(facts())
    assert line.status == "WARN"
    assert "all runs $10.00" in line.why
    assert "spend not read" in line.why


def test_capped_repo_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    _spent(monkeypatch, {"repo": 3.0, "all": 3.0})
    pol = policy_file({"Acme/Widget": {"daily_budget_usd": 3.0}})
    line = checks_spend.caps(facts(policy=pol, cfg=settings(repos=""), db=DB))
    assert line.status == "FAIL"
    assert "capped now (repo acme/widget)" in line.why


def test_capped_account_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    _spent(monkeypatch, {"account": 5.0})
    pol = policy_file({"Acme/Widget": {}}, {str(ACCOUNT_ID): {"daily_budget_usd": 5.0}})
    line = checks_spend.caps(facts(policy=pol, cfg=settings(repos=""), db=DB))
    assert line.status == "FAIL"
    assert f"account {ACCOUNT_ID}" in line.why


def test_little_room_warns_and_room_is_ok(monkeypatch: pytest.MonkeyPatch) -> None:
    _spent(monkeypatch, {"all": 9.0})
    assert checks_spend.caps(facts(db=DB)).status == "WARN"
    _spent(monkeypatch, {"all": 1.0})
    line = checks_spend.caps(facts(db=DB))
    assert line.status == "OK"
    assert "all runs $1.00 of $10.00" in line.why


def test_bump_prs_counts_only_bot_prs_of_the_repo() -> None:
    pulls: list[dict[str, Any]] = [pull(1), pull(2, login="alice"), pull(3, head_repo="fork/widget")]
    line = checks_prs.bump_prs(facts(FakeGitHub(pulls=pulls)))
    assert line.status == "OK"
    assert "[1]" in line.why


def test_no_bump_pr_warns_and_names_forks() -> None:
    line = checks_prs.bump_prs(facts(FakeGitHub(pulls=[pull(2, login="alice"), pull(3, head_repo="fork/widget")])))
    assert line.status == "WARN"
    assert "[3]" in line.why


def test_poll_mode_old_bump_pr_warns() -> None:
    gh = FakeGitHub(pulls=[pull(1, created="2026-12-01T00:00:00Z"), pull(2, created="2026-12-19T23:00:00Z")])
    now = datetime(2026, 12, 20, 12, tzinfo=UTC)
    line = checks_prs.bump_prs(facts(gh, cfg=settings(ingest="poll")), now=now)
    assert line.status == "WARN"
    assert "no run for [1]" in line.why
    assert checks_prs.bump_prs(facts(gh), now=now).status == "OK"  # webhook mode has no cut-off


def test_doctor_caps_are_the_runtimes_caps() -> None:
    """Doctor and the run build the caps in one place (workflows/runtime.spend_caps)."""
    pol = policy_file({"Acme/Widget": {"daily_budget_usd": 3.0}}, {str(ACCOUNT_ID): {"daily_budget_usd": 5.0}})
    rt = Runtime(cast(Provider, None), cast(PriceTable, None), "", budget_usd_per_day=10.0, repo_policy=pol)
    f = facts(policy=pol, cfg=settings(repos=""))
    assert tuple(checks_spend.caps_for(f)) == rt.spend_caps_for("Acme/Widget", ACCOUNT_ID)
    assert checks_spend.caps_for.__module__ == "ddra.admin.doctor.checks_spend"
    assert "spend_caps" in checks_spend.caps_for.__code__.co_names


def test_queue_text_names_the_reopen_limit() -> None:
    from ddra.admin.doctor import checks_queue
    from ddra.storage.reopen_guard import MAX_RUNS_PER_HEAD

    assert "MAX_RUNS_PER_HEAD" in checks_queue.queue.__code__.co_names
    assert MAX_RUNS_PER_HEAD == 3


def test_room_under_the_first_call_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    """The service refuses a call when spend plus its first reservation passes the cap (storage/spend_scope.over):
    $0.20 left under a $10 cap is not room for a run, so doctor must not say runs are possible."""
    from ddra.admin.retry_call_usd import first_call_usd

    need = first_call_usd(settings().model, fallback=True)
    assert need > 0.20
    _spent(monkeypatch, {"all": 9.80})
    line = checks_spend.caps(facts(db=DB))
    assert line.status == "FAIL"
    assert "all runs" in line.why
    assert "a new run waits for" in line.why
    assert "held until there is room" in line.why


def test_a_cap_smaller_than_a_run_is_a_warning(monkeypatch: pytest.MonkeyPatch) -> None:
    _spent(monkeypatch, {})
    line = checks_spend.caps(facts(cfg=settings(budget_usd_per_day=0.5), db=DB))
    assert line.status == "WARN"
    assert "smaller than a whole run may need" in line.why


def test_a_cap_smaller_than_a_call_fails_with_nothing_spent(monkeypatch: pytest.MonkeyPatch) -> None:
    _spent(monkeypatch, {})
    pol = policy_file({"Acme/Widget": {"daily_budget_usd": 0.05}})
    line = checks_spend.caps(facts(policy=pol, cfg=settings(repos=""), db=DB))
    assert line.status == "FAIL"
    assert "the cap of repo acme/widget is smaller than one model call" in line.why
    assert "raise the cap" in line.fix
