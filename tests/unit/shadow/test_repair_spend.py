"""What a failed repair books against the night cap, through the real bench path (bench.run.run_case and the agent
loop) with the sandbox's Docker calls faked: $0 when the install fails or nothing was called, the priced calls when
calls came back, the case cap only for a call whose usage is unknown. No network, no Docker, no paid call."""

import json
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from ddra.agent.mock_provider import MockProvider, final_turn, tool_turn
from ddra.agent.provider import Provider, Turn
from ddra.bench import agents
from ddra.bench.real.case import RealCase
from ddra.pricing import load_prices
from ddra.sandbox import checks
from ddra.sandbox.canonical_tree import CanonicalTree
from ddra.sandbox.check_result import CheckResult
from ddra.shadow import build, ledger, repair, report
from ddra.shadow.caps import Caps
from ddra.shadow.ledger import CaseRecord
from ddra.shadow.spend import MeteredProvider, SpendMeter
from tests.unit.shadow.test_repair import case

NOW = datetime(2026, 12, 17, 2, 0, tzinfo=UTC)
CALL_USD = 0.05
PAID = "claude-test"  # any model name but "mock": the booking rules for paid runs apply


def _case_dir(root: Path) -> Path:
    repo = root / "case" / "repo"
    repo.mkdir(parents=True)
    (repo / "package.json").write_text(json.dumps({"name": "x", "version": "1.0.0", "scripts": {"test": "node t.js"},
                                                   "dependencies": {"ky": "^2.0.0"}}))  # fmt: skip
    (repo / "package-lock.json").write_text(json.dumps({"name": "x", "lockfileVersion": 3, "requires": True,
                                                        "packages": {"": {"name": "x"}}}))  # fmt: skip
    (repo / "index.js").write_text("module.exports = () => 'broken';\n")
    (root / "case" / "hidden").mkdir()
    return root / "case"


class Sandbox:
    """Fake Docker calls: `install_ok` sets the install result; `check_raises_at` makes the n-th test run raise."""

    def __init__(self) -> None:
        self.install_ok = True
        self.check_raises_at: int | None = None
        self.checks = 0

    def install(self, tree: CanonicalTree, **_kw: object) -> CheckResult:
        return CheckResult(0 if self.install_ok else 1, "" if self.install_ok else "npm error E403", 0.1, False)

    def check(self, tree: CanonicalTree, **_kw: object) -> CheckResult:
        self.checks += 1
        if self.check_raises_at == self.checks:
            raise RuntimeError("docker: container vanished")
        return CheckResult(1, "AssertionError: broken", 0.1, False)


@pytest.fixture
def sandbox(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Sandbox:
    box = Sandbox()
    monkeypatch.setattr(checks, "install_run", box.install)
    monkeypatch.setattr(checks, "run_check", box.check)
    monkeypatch.setattr(checks, "cleanup", lambda _run_id: None)
    monkeypatch.setenv("DDRA_WORK_DIR", str(tmp_path / "cache"))
    counter = {"n": 0}

    def built(record: CaseRecord, *, root: Path | None = None) -> RealCase:
        del root
        counter["n"] += 1
        return RealCase(case_id=build.folder_name(record), kind="repair", expected="patch", package=record.package,
                        old_version=record.from_version, new_version=record.to_version, description="spend test",
                        trap="", root=_case_dir(tmp_path / f"work{counter['n']}"), reference={}, shallow=None,
                        image="node:20", test_cmd="npm test", repo_url=f"https://github.com/{record.repo}",
                        base_sha=record.head_sha, project_dir="", license="MIT", fix_sha=record.head_sha)  # fmt: skip

    monkeypatch.setattr(build, "build", built)
    return box


def _attempt(provider: Provider, meter: SpendMeter) -> repair.Attempt:
    metered = MeteredProvider(provider, meter, lambda _turn: CALL_USD)

    def agent(case, tree, check, failure):  # type: ignore[no-untyped-def]
        return agents.real(case, tree, check, failure, client=None, provider=metered, model="mock", effort="none",
                           prices=load_prices(), max_usd=0.5)  # fmt: skip

    return repair.sandbox_attempt(agent, provider="mock", model=PAID, effort="none", pricing_version="none")


def _two_reads_then_tests() -> MockProvider:
    return MockProvider([tool_turn(("read_file", {"path": "index.js"})), tool_turn(("run_tests", {})),
                         final_turn("gave up")])  # fmt: skip


class Unreachable:
    def complete(self, *, system: str, tools: list[dict[str, Any]], messages: list[dict[str, Any]]) -> Turn:
        raise RuntimeError("API connection dropped mid-call")


def _one(record: CaseRecord, attempt: repair.Attempt, meter: SpendMeter, tmp_path: Path) -> ledger.RepairRecord:
    return repair.repair_one(record, attempt, patches=tmp_path / "p", model=PAID, caps=Caps(3.0, 0.5), now=NOW,
                             meter=meter)  # fmt: skip


def test_install_failure_ends_not_repairable_at_zero_and_calls_no_model(sandbox: Sandbox, tmp_path: Path) -> None:
    sandbox.install_ok = False
    meter, provider = SpendMeter(), _two_reads_then_tests()
    result = _one(case(1), _attempt(provider, meter), meter, tmp_path)
    assert result.end_state == "NOT_REPAIRABLE: install failed: npm error E403"
    assert result.cost_usd == 0.0
    assert provider.calls == []
    assert sandbox.checks == 0  # the install screen sits before any test run and before the agent


def test_an_error_before_any_paid_call_books_nothing(sandbox: Sandbox, tmp_path: Path) -> None:
    sandbox.check_raises_at = 1  # the test run before the agent
    meter = SpendMeter()
    result = _one(case(1), _attempt(_two_reads_then_tests(), meter), meter, tmp_path)
    assert result.end_state.startswith("ERROR: RuntimeError: docker")
    assert result.cost_usd == 0.0


def test_an_error_after_priced_calls_books_their_cost(sandbox: Sandbox, tmp_path: Path) -> None:
    sandbox.check_raises_at = 2  # the agent's own run_tests, after two model calls came back
    meter, provider = SpendMeter(), _two_reads_then_tests()
    result = _one(case(1), _attempt(provider, meter), meter, tmp_path)
    assert result.end_state.startswith("ERROR: RuntimeError: docker")
    assert len(provider.calls) == 2
    assert result.cost_usd == pytest.approx(2 * CALL_USD)


def test_a_call_with_unknown_usage_books_the_case_cap(sandbox: Sandbox, tmp_path: Path) -> None:
    meter = SpendMeter()
    result = _one(case(1), _attempt(Unreachable(), meter), meter, tmp_path)
    assert result.end_state.startswith("ERROR: RuntimeError: API connection")
    assert result.cost_usd == 0.5


def test_the_night_cap_holds_across_a_mix(sandbox: Sandbox, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "ledger.jsonl"
    ledger.append(path, [case(n) for n in range(1, 7)])
    meter = SpendMeter()
    plan: list[tuple[bool, int | None, Callable[[], Provider]]] = [
        (False, None, _two_reads_then_tests),  # install fails: $0
        (True, 2, _two_reads_then_tests),  # error after two calls: $0.10
        (True, None, Unreachable),  # unknown usage: the case cap, $0.50
        (True, None, _two_reads_then_tests),  # ends NEEDS_HUMAN after three priced calls: $0.15
        (True, None, _two_reads_then_tests),
        (True, None, _two_reads_then_tests),
    ]
    real: list[float] = []

    def attempt(record: CaseRecord):  # type: ignore[no-untyped-def]
        ok, raises_at, make = plan[record.pr - 1]
        sandbox.install_ok, sandbox.check_raises_at, sandbox.checks = ok, raises_at, 0
        try:
            return _attempt(make(), meter)(record)
        finally:
            real.append(meter.known_usd)  # what the priced calls really cost

    done = repair.repair_all(path, attempt, patches=tmp_path / "p", model=PAID, caps=Caps(1.2, 0.5),
                             now=lambda: NOW, log=lambda _l: None, meter=meter)  # fmt: skip
    booked = [r.cost_usd for r in done]
    assert booked == pytest.approx([0.0, 0.1, 0.5, 0.15])  # 0.75 + 0.5 > 1.2: the fifth case does not start
    assert sum(booked) <= 1.2
    assert all(b >= r - 1e-9 for b, r in zip(booked, real, strict=True))  # never less than what the calls cost
    s = report.summarize(ledger.read_dicts(path))
    assert (s["repaired"], s["could_not_install"]) == (3, 1)
    assert s["labels"]["could_not_install"] == 1
    assert s["labels"]["not_repaired"] == 2


@pytest.mark.parametrize("metered", [True, False])
def test_a_lockfile_host_the_proxy_blocks_ends_at_zero_not_as_an_install_failure(tmp_path: Path,
                                                                                 metered: bool) -> None:  # fmt: skip
    from ddra.bench.records import RunRecord
    from ddra.shadow import lock_hosts

    def blocked(_record: CaseRecord) -> tuple[RunRecord, dict[str, bytes], dict[str, bytes]]:
        raise lock_hosts.BlockedHostError(["cdn.sheetjs.com", "git+ssh://github.com"])

    meter = SpendMeter() if metered else None
    result = repair.repair_one(case(1), blocked, patches=tmp_path / "p", model=PAID, caps=Caps(3.0, 0.5), now=NOW,
                               meter=meter)  # fmt: skip
    assert result.end_state == "NOT_REPAIRABLE: lockfile host blocked: cdn.sheetjs.com, git+ssh://github.com"
    assert result.cost_usd == 0.0
    assert ledger.host_blocked(result.end_state)
    assert not ledger.install_failed(result.end_state)
