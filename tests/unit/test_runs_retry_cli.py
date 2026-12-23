"""`ddra-admin runs retry` without a database: its arguments, the settings it refuses, the rules it checks in order,
and that it never runs a workflow itself."""

import ast
import io
from pathlib import Path
from typing import Any

import pytest

from ddra.admin import cli, retry_caps, retry_check, runs_cli, runs_retry
from ddra.admin.retry_reasons import CRASHED, RETRYABLE, allowed
from ddra.admin.retry_select import Candidate
from ddra.core.config import Settings
from ddra.core.repo_settings import AccountEntry, RepoEntry, RepoPolicy
from ddra.core.states import State
from ddra.core.update_bots import DEFAULT_UPDATE_BOTS
from ddra.storage.spend_scope import Cap
from ddra.workflows.runtime import Runtime

REPO = "acme/widget"
LISTED = RepoPolicy.from_repo_list((REPO,), "approve_first")
ADMIN = Path(__file__).parents[2] / "src" / "ddra" / "admin"


def _run(**kw: Any) -> Candidate:
    base: dict[str, Any] = {
        "run_id": "r1",
        "repo": REPO,
        "pr_number": 1,
        "head_sha": "h1",
        "state": State.FAILED,
        "reason": "docker_unavailable",
        "account_id": None,
        "newest": "r1",
        "retried_as": None,
    }
    return Candidate(**(base | kw))


def _pull(**kw: Any) -> dict[str, Any]:
    base = {
        "state": "open",
        "merged": False,
        "user": {"login": "dependabot[bot]", "type": "Bot"},
        "head": {"sha": "h1", "repo": {"full_name": REPO}},
        "base": {"sha": "b"},
    }
    return base | kw


@pytest.mark.parametrize(("text", "seconds"), [("24h", 86400.0), ("90m", 5400.0), ("7d", 604800.0), ("1.5h", 5400.0)])
def test_since_takes_minutes_hours_and_days(text: str, seconds: float) -> None:
    assert runs_cli.since_seconds(text) == seconds


@pytest.mark.parametrize("text", ["24", "0h", "-1h", "1w", "h", ""])
def test_since_refuses_anything_else(text: str) -> None:
    with pytest.raises(ValueError, match="--since"):
        runs_cli.since_seconds(text)


def test_an_ended_outage_run_passes_the_database_rules() -> None:
    assert retry_check.from_database(_run(), LISTED, RETRYABLE) is None
    assert retry_check.from_database(_run(reason="workflow_version_retired"), LISTED, RETRYABLE) is None
    assert retry_check.from_database(_run(state=State.NEEDS_HUMAN, reason="daily_cap"), LISTED, RETRYABLE) is None


@pytest.mark.parametrize(
    ("run", "why"),
    [
        (_run(state=State.REPAIRING, reason=None), "still active (REPAIRING): only an ended run is retried"),
        (_run(state=State.NEEDS_HUMAN, reason="agent_budget"), "not an outage"),
        (_run(reason="daily_cap"), "not an outage"),  # only NEEDS_HUMAN carries it
        (_run(reason="internal_error:KeyError"), "not an outage"),
        (_run(reason="workflow_cancelled"), "not an outage"),
        (_run(state=State.CANCELLED, reason="pr_not_open"), "not an outage"),
        (_run(reason=CRASHED), "a crash loop: retried only with --include-crashed"),
        (_run(retried_as="r2"), "already retried as r2"),
        (_run(newest="r9"), "the PR has a newer run, r9"),
        (_run(repo="old/repo"), "old/repo is not listed in DDRA_REPOS"),
    ],
)
def test_the_database_rules_say_why(run: Candidate, why: str) -> None:
    found = retry_check.from_database(run, LISTED, RETRYABLE)
    assert found is not None
    assert found.startswith(why)


@pytest.mark.parametrize(
    ("pull", "ours", "head_runs", "why"),
    [
        (_pull(), False, 0, None),
        (_pull(), False, 2, None),
        (_pull(merged=True, state="closed"), False, 0, "the PR is merged"),
        (_pull(state="closed"), False, 0, "the PR is closed"),
        (_pull(user={"login": "octocat"}), False, 0, "author octocat is not an update bot"),
        (_pull(head={"sha": "h1", "repo": {"full_name": "fork/widget"}}), False, 0, "head branch is in a fork"),
        (_pull(), True, 0, "the PR's head is a commit ddra pushed"),
        (_pull(), False, 3, "its head already had 3 runs (limit 3; outage endings not counted)"),
    ],
)
def test_the_pull_rules_say_why(pull: dict[str, Any], ours: bool, head_runs: int, why: str | None) -> None:
    found = retry_check.from_pull(_run(), pull, our_commit=ours, head_runs=head_runs, bots=DEFAULT_UPDATE_BOTS)
    if why is None:
        assert found is None
    else:
        assert found is not None
        assert why in found


def test_the_caps_are_the_ones_the_workflow_checks() -> None:
    policy = RepoPolicy(repos={REPO: RepoEntry(daily_budget_usd=2)}, accounts={"7": AccountEntry(daily_budget_usd=3)})
    runtime = Runtime(provider=None, prices=None, database_url="", budget_usd_per_day=9, repo_policy=policy)  # type: ignore[arg-type]
    for account in (7, 8, None):
        assert retry_caps.caps(policy, 9, REPO, account) == runtime.spend_caps_for(REPO, account)
    assert retry_caps.caps(LISTED, 9, REPO, None) == (Cap("all", 9),)


def _settings(**extra: Any) -> Settings:
    return Settings(_env_file=None, database_url="postgresql://nowhere/none", **extra)  # type: ignore[call-arg]


def _admin(argv: list[str], settings: Settings) -> tuple[int, str]:
    out = io.StringIO()
    code = cli.main(argv, settings=lambda: settings, out=out)
    return code, out.getvalue()


def test_no_daily_cap_is_refused_before_github_or_the_database() -> None:
    code, text = _admin(["runs", "retry"], _settings(repos=REPO))
    assert code == 1
    assert "DDRA_BUDGET_USD_PER_DAY is not set" in text


def test_no_repo_list_is_refused() -> None:
    code, text = _admin(["runs", "retry"], _settings(budget_usd_per_day=5))
    assert code == 1
    assert "no repositories are listed" in text


def test_a_bad_since_is_a_usage_error() -> None:
    code, text = _admin(["runs", "retry", "--since", "forever"], _settings(repos=REPO, budget_usd_per_day=5))
    assert code == 2
    assert "--since" in text


def test_the_arguments_reach_the_command(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    def command(args: Any, settings: Any, write: Any, database_url: str | None) -> int:
        seen.update(vars(args), url=database_url)
        return 0

    monkeypatch.setattr(runs_cli, "command", command)
    argv = ["--database-url", "postgresql://x/y", "runs", "retry", "--since", "2d", "--run", "a", "--run", "b"]
    assert cli.main([*argv, "--repo", REPO, "--yes"], settings=_settings) == 0
    assert seen["since"] == "2d"
    assert seen["run_ids"] == ["a", "b"]
    assert seen["repo"] == REPO
    assert seen["yes"] is True
    assert seen["url"] == "postgresql://x/y"


def test_without_yes_nothing_is_made() -> None:
    args = cli._parser().parse_args(["runs", "retry"])
    assert args.yes is False
    assert args.since == "24h"
    assert args.run_ids is None


def test_the_help_names_runs_retry() -> None:
    assert "runs retry" in cli._parser().format_help()


def test_runs_retry_never_runs_a_workflow_itself() -> None:
    """No runtime, no DBOS, no workflow code: the run it makes is started by ddra-serve, so the approvers, push
    policy and caps that apply are the service's own, as for a run made from a webhook."""
    modules = [
        "runs_cli.py",
        "runs_retry.py",
        "retry_check.py",
        "retry_caps.py",
        "retry_create.py",
        "retry_select.py",
        "retry_call_usd.py",
    ]
    for name in modules:
        tree = ast.parse((ADMIN / name).read_text())
        imported = {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        imported |= {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        allowed_here = {"ddra.workflows.reserve_steps"}  # the pricing of one call's reservation, nothing it runs
        bad = {m for m in imported if m.startswith(("dbos", "ddra.workflows", "ddra.app")) and m not in allowed_here}
        assert not bad, name


def test_each_line_says_retry_or_skip() -> None:
    from ddra.admin.runs_retry import Line

    go = Line("r1", "FAILED docker_unavailable", head="a" * 40)
    made = Line("r1", "FAILED docker_unavailable", new_run="r2", head="a" * 40)
    skip = Line("r3", "FAILED github_unavailable", skip="the PR is closed")
    assert go.text(apply=False) == "retry  r1  FAILED docker_unavailable: would make a new run for head aaaaaaaaaaaa"
    assert made.text(apply=True) == "retry  r1  FAILED docker_unavailable: new run r2 for head aaaaaaaaaaaa, waiting"
    assert skip.text(apply=True) == "skip   r3  FAILED github_unavailable: the PR is closed"
    assert runs_cli._summary([go, skip], apply=False).startswith("dry run: 1 to retry, 1 skipped. Nothing changed")


def test_a_crash_loop_needs_the_flag_and_a_bug_never_passes() -> None:
    assert retry_check.from_database(_run(reason=CRASHED), LISTED, allowed(include_crashed=True)) is None
    for flag in (False, True):
        found = retry_check.from_database(_run(reason="internal_error:KeyError"), LISTED, allowed(flag))
        assert found == "not an outage or a daily cap, so not retried"


def test_the_first_call_floor_is_below_any_real_reservation() -> None:
    """runs retry's floor: zero counted input. The workflow's reservation for any real request is at least that."""
    from ddra.admin.retry_call_usd import first_call_usd
    from ddra.agent.anthropic_provider import AnthropicProvider
    from ddra.pricing import load_prices
    from ddra.workflows.reserve_steps import worst_case_usd

    model = Settings(_env_file=None).model  # type: ignore[call-arg]
    floor = first_call_usd(model, fallback=True)
    assert floor > 0
    provider = AnthropicProvider(None, model=model)  # type: ignore[arg-type]
    for counted in (1, 5_000, 200_000):
        real = worst_case_usd(
            load_prices(), model, counted_input=provider.per_call_input(counted), max_tokens=provider.max_tokens
        )
        assert real >= floor
    assert first_call_usd("mock", fallback=True) == 0.0


def test_the_help_says_what_is_never_retried() -> None:
    assert "internal_error" in runs_cli.EPILOG
    assert CRASHED in runs_cli.EPILOG
    args = cli._parser().parse_args(["runs", "retry", "--include-crashed"])
    assert args.include_crashed is True


def test_include_crashed_prints_a_warning(monkeypatch: pytest.MonkeyPatch) -> None:
    import contextlib

    seen: dict[str, Any] = {}

    def run(conn: Any, service: Any, **kw: Any) -> list[Any]:
        seen.update(kw, call_usd=service.call_usd)
        return []

    monkeypatch.setattr(runs_cli, "connect", lambda url: contextlib.nullcontext(None))
    monkeypatch.setattr(runs_cli, "check", lambda conn: [])
    monkeypatch.setattr(runs_retry, "run", run)
    out = io.StringIO()
    args = cli._parser().parse_args(["runs", "retry", "--include-crashed"])
    settings = _settings(repos=REPO, budget_usd_per_day=5)
    code = runs_cli.command(args, lambda: settings, out.write, None, app=lambda cfg: (None, lambda repo: 1, "b"))
    assert code == 0
    assert out.getvalue().startswith("WARNING: --include-crashed")
    assert seen["include_crashed"] is True
    assert seen["call_usd"] > 0
