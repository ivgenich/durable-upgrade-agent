"""The caps the admission holds runs by, built from the settings (app/cap_gate.py), and the room a start needs."""

import logging

import pytest

from ddra.admin.retry_call_usd import first_call_usd
from ddra.app import cap_gate
from ddra.core.config import Settings
from ddra.core.repo_settings import AccountEntry, RepoEntry, RepoPolicy
from ddra.mac import held_runs
from ddra.mac.held_runs import HeldRun
from ddra.storage.spend_scope import Cap
from ddra.workflows.first_call import opening_call_usd, start_room_usd

POLICY = RepoPolicy(
    repos={"acme/widget": RepoEntry(daily_budget_usd=0.05), "acme/docs": RepoEntry()},
    accounts={"7": AccountEntry(daily_budget_usd=3.0)},
)


def _cfg(day: float | None) -> Settings:
    return Settings(_env_file=None, budget_usd_per_day=day)  # type: ignore[call-arg]


def test_the_gate_has_the_caps_a_run_is_held_to() -> None:
    gate = cap_gate.build(_cfg(10.0), POLICY)
    assert gate is not None
    assert gate.caps_for("Acme/Widget", 7) == (
        Cap("all", 10.0),
        Cap("account", 3.0, "7"),
        Cap("repo", 0.05, "acme/widget"),
    )
    assert gate.need_usd == opening_call_usd(_cfg(None).model, fallback=True)
    assert gate.start_usd == start_room_usd(_cfg(None).model, fallback=True) == 2.5 * gate.need_usd


def test_no_cap_no_gate() -> None:
    assert cap_gate.build(_cfg(None), RepoPolicy(repos={"acme/docs": RepoEntry()})) is None


def test_a_cap_smaller_than_a_call_is_an_error_in_the_log(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.ERROR):
        cap_gate.build(_cfg(10.0), POLICY)
    assert len(caplog.records) == 1
    assert "repo acme/widget" in caplog.text
    assert "daily_cap" in caplog.text


def test_a_cap_smaller_than_a_run_is_a_warning(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING):
        cap_gate.build(_cfg(0.5), RepoPolicy(repos={}))
        cap_gate.build(_cfg(5.0), RepoPolicy(repos={}))
    assert [r.levelname for r in caplog.records] == ["WARNING"]
    assert "all runs" in caplog.text


def test_the_room_a_start_needs_is_over_the_lower_bound_and_follows_the_fallback() -> None:
    model = _cfg(None).model
    assert opening_call_usd(model, fallback=True) > first_call_usd(model, fallback=True)
    assert start_room_usd(model, fallback=False) < start_room_usd(model, fallback=True)
    assert start_room_usd("mock", fallback=True) == 0.0


def test_held_runs_by_kind_and_one_alert_for_each_kind() -> None:
    held = [
        HeldRun("r1", "repo", "repo a/b", 7 * 3600.0),
        HeldRun("r2", "repo", "repo a/c", 8 * 3600.0),
        HeldRun("r3", "account", "account 7", 3600.0),
    ]
    assert held_runs.by_kind(held) == {"all": 0, "account": 1, "repo": 2}
    found = held_runs.alert_texts(held, 6 * 3600.0)
    assert [key for key, _ in found] == ["held:repo"]
    assert "repo a/c: r2" in found[0][1]
    assert "daily_budget_usd" in found[0][1]
    assert held_runs.alert_texts([], 0) == []
