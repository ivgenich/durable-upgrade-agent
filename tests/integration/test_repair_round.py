"""The repair round in-process on DBOS, with the sandbox faked (no Docker) and a scripted model ($0).

Covers: rebuilding a wiped work folder on replay, run-wide budget from usage rows, runtime limits recorded at
the start, the recorded random nonce, unpriced models stopping the round, and transient-error retries.
"""

import shutil
import time
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import anthropic
import httpx
import pytest
from dbos import DBOS, SetWorkflowID

from ddra.agent.anthropic_provider import AnthropicProvider
from ddra.agent.mock_provider import MockProvider, final_turn, tool_turn
from ddra.agent.pricing import PriceTable
from ddra.agent.provider import Turn, Usage
from ddra.core.repo_settings import AccountEntry, RepoEntry, RepoPolicy
from ddra.sandbox import checks
from ddra.sandbox.canonical_tree import CanonicalTree
from ddra.sandbox.checks import CheckResult
from ddra.storage.db import Conn
from ddra.workflows import durable_retry, model_retry, reserve_steps, round_rebuild, runtime
from ddra.workflows import repair_round as round_module
from ddra.workflows.dbos_setup import dbos_config
from ddra.workflows.repair_round import repair_round
from ddra.workflows.usage import record_usage
from tests.helpers import PRICE_FILE

pytestmark = pytest.mark.integration
ROOT = Path(__file__).parents[2]
FIXTURE = ROOT / "tests" / "fixtures" / "rename_api"
PRICES = PriceTable.load(PRICE_FILE)
RUN_ID = "ddra:v1:o/r:1:h1"
SCRIPT = [
    tool_turn(("search_code", {"pattern": "oldFormat"})),
    tool_turn(("edit_file", {"path": "src/greet.js", "old_string": "fmt.oldFormat(", "new_string": "fmt.format("})),
    tool_turn(("run_tests", {})),
    final_turn("fmt 2.0 renamed oldFormat() to format()."),
]


@dataclass
class Sandbox:
    installs: list[Path] = field(default_factory=list)

    def install(self, tree: CanonicalTree, *, run_id: str, image: str, snapshot_dir: Path) -> CheckResult:
        self.installs.append(snapshot_dir)
        snapshot_dir.mkdir(parents=True, exist_ok=True)
        tree.deps_snapshot = snapshot_dir
        return CheckResult(0, "installed", 0.1, False)

    def run_check(self, tree: CanonicalTree, *, run_id: str, check_no: int, image: str, command: str) -> CheckResult:
        ok = b"fmt.format(" in tree.read("src/greet.js").content
        return CheckResult(0 if ok else 1, "pass" if ok else "TypeError: fmt.oldFormat is not a function", 0.1, False)


@dataclass
class Env:
    url: str
    conn: Conn
    tmp: Path
    sandbox: Sandbox

    def configure(self, provider: Any, **limits: Any) -> None:
        runtime.configure(runtime.Runtime(provider, PRICES, self.url, work_dir=self.tmp / "runs", **limits))

    def spec(self, **extra: Any) -> dict[str, Any]:
        repo = self.tmp / "work" / "head"
        if not repo.exists():
            shutil.copytree(FIXTURE, repo)
        return {
            "run_id": RUN_ID,
            "repo_dir": str(repo),
            "snapshot_dir": str(self.tmp / "work" / "deps"),
            "image": "img",
            "test_cmd": "npm test",
            "package": "fmt",
            "old_version": "1.4.0",
            "new_version": "2.0.0",
            **extra,
        }

    def usage(self) -> list[tuple[Any, ...]]:
        return self.conn.execute(
            "SELECT call_key, usd, pricing_version FROM usage_records WHERE run_id = %s ORDER BY created_at, call_key",
            (RUN_ID,),
        ).fetchall()


@pytest.fixture
def env(conn: Conn, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Env]:
    i = conn.info
    url = f"postgresql://{i.user}:{i.password}@{i.host}:{i.port}/{i.dbname}"
    conn.execute(
        "INSERT INTO repair_runs (run_id, repo, pr_number, initial_head_sha, base_sha, state)"
        " VALUES (%s, 'o/r', 1, 'h1', 'b1', 'REPAIRING')",
        (RUN_ID,),
    )
    conn.commit()
    sandbox = Sandbox()
    monkeypatch.setattr(checks, "install", sandbox.install)
    monkeypatch.setattr(checks, "run_check", sandbox.run_check)
    monkeypatch.setattr(model_retry, "BASE_DELAY_S", 0.001)
    DBOS(config=dbos_config(url, name="ddra-round-test"))
    DBOS.launch()
    try:
        yield Env(url, conn, tmp_path, sandbox)
    finally:
        DBOS.destroy()


def _run(spec: dict[str, Any], workflow_id: str = "round-1") -> dict[str, Any]:
    with SetWorkflowID(workflow_id):
        result: dict[str, Any] = DBOS.start_workflow(repair_round, spec).get_result()
    return result


def _step_output(workflow_id: str, name: str) -> Any:
    return next(s["output"] for s in DBOS.list_workflow_steps(workflow_id) if s["function_name"].endswith(name))


def _priced(turn: Turn, usd: float) -> Turn:
    # claude-sonnet-5-5 input is $2 per million tokens
    return replace(turn, model="claude-sonnet-5-5", usage=Usage(int(usd * 500_000), 0))


@dataclass
class Counting:
    """A scripted model that requests sonnet and counts tokens like the API: each call's worst case is about $0.40
    (40,000 max output tokens x $10/M, plus the counted input with its margin at the cache-write rate)."""

    inner: MockProvider
    model: str = "claude-sonnet-5-5"
    max_tokens: int = 40_000
    counted: int = 0
    counts: list[int] = field(default_factory=list)

    def count_input_tokens(self, *, system: str, tools: list[dict[str, Any]], messages: list[dict[str, Any]]) -> int:
        self.counts.append(len(messages))
        return self.counted

    def complete(self, *, system: str, tools: list[dict[str, Any]], messages: list[dict[str, Any]]) -> Turn:
        return self.inner.complete(system=system, tools=tools, messages=messages)


def test_mock_round_repairs_and_records_one_row_per_call(env: Env) -> None:
    env.configure(MockProvider(list(SCRIPT)))
    result = _run(env.spec())
    assert (result["outcome"], list(result["patch"])) == ("done", ["src/greet.js"])
    assert [r[0] for r in env.usage()] == [f"{RUN_ID}:1:{n}" for n in (1, 2, 3, 4)]


def test_replay_with_a_wiped_work_folder_rebuilds_it(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    env.configure(MockProvider(list(SCRIPT)))
    spec = env.spec()
    first = _run(spec)
    shutil.rmtree(env.tmp / "work")  # the work folder is gone, the parent has not rebuilt it
    checkouts: list[tuple[str, str, str]] = []

    def checkout(repo: str, sha: str, dest: str) -> str:
        checkouts.append((repo, sha, dest))
        shutil.copytree(FIXTURE, dest)
        return dest

    monkeypatch.setattr(round_rebuild, "ensure_checkout", checkout)
    first_model_step = next(
        s["function_id"] for s in DBOS.list_workflow_steps("round-1") if s["function_name"].endswith("model_turn_step")
    )
    replayed: dict[str, Any] = DBOS.fork_workflow("round-1", first_model_step).get_result()
    assert checkouts == [("o/r", "h1", spec["repo_dir"])]  # from the run row, at its head sha
    assert env.sandbox.installs == [Path(spec["snapshot_dir"])] * 2  # the recorded install, then the re-install
    assert replayed["patch_sha256"] == first["patch_sha256"]
    assert replayed["outcome"] == "done"


def test_budget_charges_the_runs_usage_rows_including_earlier_spend(env: Env) -> None:
    # A crashed earlier attempt paid $0.50 that no recorded step remembers: its row still counts.
    record_usage(
        env.conn,
        call_key=f"{RUN_ID}:1:1",
        request_id="req_crashed",
        run_id=RUN_ID,
        turn=_priced(SCRIPT[0], 0.5),
        usd=0.5,
        pricing_version=PRICES.version,
    )
    mock = MockProvider([_priced(t, 0.3) for t in SCRIPT])
    env.configure(Counting(mock), budget_usd_per_run=1.0)  # no max_usd in the spec: the runtime's limit applies
    result = _run(env.spec())
    # $0.50 spent + ~$0.40 worst case <= $1.00: one call ($0.30) is made; $0.80 + $0.40 > $1.00 stops the next.
    assert result["outcome"] == "budget"
    assert "reason" not in result  # the run's own budget: agent_budget
    assert len(mock.calls) == 1
    assert result["usd"] == pytest.approx(0.8)
    total = env.conn.execute("SELECT sum(usd) FROM usage_records WHERE run_id = %s", (RUN_ID,)).fetchone()
    assert total == (Decimal("0.800000"),)


def test_runtime_call_limits_apply_unless_the_spec_overrides(env: Env) -> None:
    env.configure(MockProvider(list(SCRIPT)), max_llm_calls=1)
    assert _run(env.spec(), "round-limited")["outcome"] == "budget"
    assert _step_output("round-limited", "begin_round_step")["max_llm_calls"] == 1
    env.configure(MockProvider(list(SCRIPT)), max_llm_calls=1)
    assert _run(env.spec(round_no=2, max_llm_calls=4), "round-override")["outcome"] == "done"


def test_the_prompt_nonce_is_random_and_recorded(env: Env) -> None:
    mock = MockProvider(list(SCRIPT))
    env.configure(mock)
    _run(env.spec())
    nonce = _step_output("round-1", "begin_round_step")["nonce"]
    assert len(nonce) == 32
    assert int(nonce, 16) >= 0
    first_message = mock.calls[0][0]["content"]
    assert nonce in first_message
    assert f"untrusted-ci-{RUN_ID[-8:]}" not in first_message


def test_an_unpriced_model_stops_the_round_and_is_charged_the_worst_case(env: Env) -> None:
    mock = MockProvider([replace(t, model="claude-from-the-future") for t in SCRIPT])
    env.configure(mock)  # MockProvider requests no model, and the reply's model has no price
    result = _run(env.spec())
    assert result["outcome"] == "budget"
    assert "no price" in result["final_text"]
    assert len(mock.calls) == 1
    assert env.usage() == [(f"{RUN_ID}:1:1", Decimal("0.400000"), f"{PRICES.version}:unpriced")]


@dataclass
class Overloaded:
    inner: MockProvider
    failures: int = 2

    def complete(self, *, system: str, tools: list[dict[str, Any]], messages: list[dict[str, Any]]) -> Turn:
        if self.failures:
            self.failures -= 1
            req = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
            raise anthropic.OverloadedError(
                "overloaded", response=cast(Any, httpx.Response(529, request=req)), body=None
            )
        return self.inner.complete(system=system, tools=tools, messages=messages)


def test_each_answered_call_settles_its_daily_reservation(env: Env) -> None:
    """M6: the model step replaces its reservation with the usage row; a leftover would count the call twice."""
    env.configure(MockProvider([_priced(t, 0.01) for t in SCRIPT]), budget_usd_per_run=5.0, budget_usd_per_day=10.0)
    assert _run(env.spec(), "round-settles")["outcome"] == "done"
    assert len(env.usage()) == 4
    left = env.conn.execute("SELECT count(*) FROM spend_reservations").fetchone()
    assert left is not None
    assert left[0] == 0


def test_transient_provider_errors_are_retried_inside_the_step(env: Env) -> None:
    env.configure(Overloaded(MockProvider(list(SCRIPT))))
    assert _run(env.spec())["outcome"] == "done"
    assert len(env.usage()) == 4  # failed attempts are not billed and leave no rows


def test_the_reservation_counts_the_input_so_a_big_context_stops_the_round(env: Env) -> None:
    """F9: the per-call reservation is the counted input + max output at the model's prices, not a constant."""
    counting = Counting(MockProvider([_priced(t, 0.01) for t in SCRIPT]), max_tokens=16_000, counted=150_000)
    env.configure(counting, budget_usd_per_run=0.5)
    # 16k x $10/M = $0.16 output, plus ~158.5k input x $2.50/M = ~$0.40: $0.56 > $0.50 before the first call.
    result = _run(env.spec())
    assert result["outcome"] == "budget"
    assert counting.inner.calls == []
    assert env.usage() == []


def test_a_long_model_outage_is_waited_out_durably_and_charged_once(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    """F3: more failures than the in-step retries allow: the round sleeps through DBOS and calls the step again."""
    monkeypatch.setattr(durable_retry, "OUTAGE_DELAYS_S", (0.01, 0.01, 0.01))
    env.configure(Overloaded(MockProvider(list(SCRIPT)), failures=model_retry.MAX_ATTEMPTS * 2 + 1))
    assert _run(env.spec(), "round-outage")["outcome"] == "done"
    assert len(env.usage()) == 4  # failed attempts are not billed: one row per answered call, none twice
    names = [st["function_name"] for st in DBOS.list_workflow_steps("round-outage")]
    assert names.count("DBOS.sleep") == 2
    assert len([n for n in names if n.endswith("model_turn_step")]) == 4 + 2


def test_an_outage_longer_than_the_schedule_ends_with_its_own_reason(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(durable_retry, "OUTAGE_DELAYS_S", (0.01,))
    env.configure(Overloaded(MockProvider(list(SCRIPT)), failures=10_000))
    with pytest.raises(durable_retry.ModelUnavailableError) as info:
        _run(env.spec(), "round-down")
    assert info.value.reason == "model_unavailable"
    assert env.usage() == []


def test_the_spend_cap_across_runs_stops_a_round_before_the_call(env: Env) -> None:
    """M6: another run already spent today's cap; this round makes no call."""
    record_usage(
        env.conn,
        call_key="other:1:1",
        request_id="req_other",
        run_id=RUN_ID,
        turn=_priced(SCRIPT[0], 0.95),
        usd=0.95,
        pricing_version=PRICES.version,
    )
    counting = Counting(MockProvider([_priced(t, 0.01) for t in SCRIPT]), max_tokens=16_000)
    env.configure(counting, budget_usd_per_run=5.0, budget_usd_per_day=1.0)
    result = _run(env.spec(), "round-capped")
    assert result["outcome"] == "budget"
    assert "spend cap of all runs" in result["final_text"]
    assert result["reason"] == "daily_cap"
    assert counting.inner.calls == []


ACCOUNT = 4242
ACCOUNT_CAP = RepoPolicy(repos={"o/r": RepoEntry()}, accounts={str(ACCOUNT): AccountEntry(daily_budget_usd=1.0)})


def _account_spent(env: Env, usd: float) -> Counting:
    """The run's account has spent `usd` today; the account's lookup names it, and only its cap is tight."""
    record_usage(
        env.conn,
        call_key="earlier:1:1",
        request_id="req_earlier",
        run_id=RUN_ID,
        turn=_priced(SCRIPT[0], usd),
        usd=usd,
        pricing_version=PRICES.version,
    )
    counting = Counting(MockProvider([_priced(t, 0.01) for t in SCRIPT]), max_tokens=16_000)
    env.configure(
        counting,
        budget_usd_per_run=5.0,
        budget_usd_per_day=100.0,
        repo_policy=ACCOUNT_CAP,
        account_of=lambda _repo: ACCOUNT,
    )
    return counting


def test_the_accounts_cap_stops_the_round_at_the_reservation(env: Env) -> None:
    """The account recorded by begin_round_step reaches the reservation step."""
    counting = _account_spent(env, 0.95)
    result = _run(env.spec(), "round-account")
    assert result["outcome"] == "budget"
    assert f"spend cap of account {ACCOUNT}" in result["final_text"]
    assert "replay check" not in result["final_text"]  # refused by the reservation, not later by the model step
    assert result["reason"] == "daily_cap"
    assert counting.inner.calls == []


def test_the_accounts_cap_stops_a_replayed_call_in_the_model_step(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    """A reservation recorded before the account spent its cap (a replay): the model step reads the account's cap
    again and calls nothing."""
    counting = _account_spent(env, 0.995)  # this call's $0.01 would pass the account's $1
    allowed = {"usd": 0.01, "allowed": True, "day_spent": None, "day_cap": None, "cap_label": None}
    monkeypatch.setattr(round_module, "reserve_call_step", lambda *_a: allowed)
    result = _run(env.spec(), "round-account-replay")
    assert result["outcome"] == "budget"
    assert f"account {ACCOUNT} in 24 hours (replay check)" in result["final_text"]
    assert result["reason"] == "daily_cap"
    assert counting.inner.calls == []


@pytest.mark.parametrize("where", ["reservation", "model step"])
def test_a_refusal_recorded_before_the_reason_existed_ends_as_it_did(
    env: Env, monkeypatch: pytest.MonkeyPatch, where: str
) -> None:
    """v0.7.0's records have no `daily_cap` mark: the round's replay gives no reason, so the run ends agent_budget."""
    counting = _account_spent(env, 0.95)
    label = f"account {ACCOUNT}"
    allowed = {"usd": 0.01, "allowed": True, "day_spent": None, "day_cap": None, "cap_label": None}
    refused = {"usd": 0.2, "allowed": False, "day_spent": 0.95, "day_cap": 1.0, "cap_label": label}
    if where == "reservation":
        monkeypatch.setattr(round_module, "reserve_call_step", lambda *_a: refused)
    else:
        why = {"refused": f"the $1.00 spend cap of {label} in 24 hours (replay check)"}
        monkeypatch.setattr(round_module, "reserve_call_step", lambda *_a: allowed)
        monkeypatch.setattr(round_module, "model_turn_step", lambda *_a, **_k: why)
    result = _run(env.spec(), f"round-old-{where.split()[0]}")
    assert result["outcome"] == "budget"
    assert "reason" not in result
    assert counting.inner.calls == []


def test_the_runs_own_cap_read_again_by_the_model_step_gives_no_daily_cap(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    counting = _account_spent(env, 0.5)
    env.configure(counting, budget_usd_per_run=0.6, budget_usd_per_day=100.0)
    allowed = {"usd": 0.05, "allowed": True, "day_spent": None, "day_cap": None, "cap_label": None}

    def reserve(*_a: Any) -> dict[str, Any]:  # after it, a killed call of this run is counted at its worst case
        env.conn.execute(
            "INSERT INTO call_intents (call_key, run_id, usd, orphaned_usd, orphaned_calls)"
            " VALUES ('k', %s, 0.1, 0.1, 1)",
            (RUN_ID,),
        )
        env.conn.commit()
        return allowed

    monkeypatch.setattr(round_module, "reserve_call_step", reserve)
    result = _run(env.spec(), "round-own-cap")
    assert "the run's $0.60 cap" in result["final_text"]
    assert "reason" not in result
    assert counting.inner.calls == []


class _TimesOut:
    """An Anthropic client whose create always times out after the request left; count_tokens answers 30,000."""

    def __init__(self) -> None:
        self.creates = 0
        self.messages = self
        self.beta = self
        self.max_retries = 0

    def create(self, **_: Any) -> Any:
        self.creates += 1
        raise anthropic.APITimeoutError(request=cast(Any, httpx.Request("POST", "https://api.anthropic.com/v1/x")))

    def count_tokens(self, **_: Any) -> Any:
        return type("R", (), {"input_tokens": 30_000})()


def test_timed_out_calls_are_recorded_at_their_reservations_and_retried_once(env: Env) -> None:
    """R3-08: the API may bill a request the client gave up on. Each timed-out call's usage row carries its own
    reservation (which covers the fallback attempt too), every reservation is settled by its row, the round reserves
    again and calls once more, and the second timeout ends the round for a human."""
    client = _TimesOut()
    env.configure(
        AnthropicProvider(cast(Any, client), model="claude-sonnet-5-5"), budget_usd_per_run=2.0, budget_usd_per_day=10.0
    )
    result = _run(env.spec(), "round-timeout")
    assert result["outcome"] == "error"
    assert "timed out again" in result["final_text"]
    assert client.creates == 2
    steps: list[Any] = DBOS.list_workflow_steps("round-timeout") or []
    reserved = [s["output"]["usd"] for s in steps if s["function_name"].endswith("reserve_call_step")]
    assert len(reserved) == 2
    assert all(r > 0 for r in reserved)
    assert env.usage() == [
        (f"{RUN_ID}:1:{n}", Decimal(str(round(r, 6))), PRICES.version) for n, r in zip((1, 2), reserved, strict=True)
    ]
    assert result["usd"] == pytest.approx(sum(reserved))
    assert result["usd"] <= 2.0
    left = env.conn.execute("SELECT count(*) FROM spend_reservations").fetchone()
    assert left == (0,)


class _Answers:
    """An API that answers with SCRIPT and records what each create was sent. The process dies before `die_at`."""

    def __init__(self, die_at: int | None = None) -> None:
        self.creates: list[dict[str, Any]] = []
        self.messages = self
        self.beta = self
        self.max_retries = 0
        self.die_at = die_at

    def count_tokens(self, **_: Any) -> Any:
        return SimpleNamespace(input_tokens=1_000)

    def create(self, **kwargs: Any) -> Any:
        turn_no = sum(1 for m in kwargs["messages"] if m["role"] == "assistant") + 1
        if self.die_at == turn_no:
            raise SystemExit("killed")
        self.creates.append(kwargs)
        turn = SCRIPT[turn_no - 1]
        blocks = [SimpleNamespace(**b, to_dict=lambda b=b: b) for b in turn.content]
        usage = SimpleNamespace(
            input_tokens=10, output_tokens=10, cache_read_input_tokens=0, cache_creation_input_tokens=0
        )
        return SimpleNamespace(
            content=blocks, stop_reason=turn.stop_reason, usage=usage, model="claude-sonnet-5-5", _request_id=None
        )


@pytest.mark.parametrize(
    ("before", "after", "old_record"),
    [(False, True, False), (True, False, False), (True, False, True)],  # v0.7.0 always reserved for both attempts
)
def test_a_round_replays_when_the_fallback_setting_changed(
    env: Env, monkeypatch: pytest.MonkeyPatch, before: bool, after: bool, old_record: bool
) -> None:
    """Killed after turn 2 was reserved with one value, resumed with the other. The steps replay; turn 2's call makes
    no more attempts than its recorded reservation covers, and later turns follow the setting."""
    if old_record:
        real = reserve_steps.reserve_call_step
        monkeypatch.setattr(
            round_module, "reserve_call_step", lambda *a: {k: v for k, v in real(*a).items() if k != "attempts"}
        )
    caps = {"budget_usd_per_run": 2.0, "budget_usd_per_day": 10.0}
    dying = _Answers(die_at=2)
    env.configure(AnthropicProvider(cast(Any, dying), model="claude-sonnet-5-5", fallback=before), **caps)
    with SetWorkflowID("round-flip"):
        handle = DBOS.start_workflow(repair_round, env.spec())
    _until_turn_2_is_calling(env)
    DBOS.destroy()
    resumed = _Answers()
    env.configure(AnthropicProvider(cast(Any, resumed), model="claude-sonnet-5-5", fallback=after), **caps)
    DBOS(config=dbos_config(env.url, name="ddra-round-test"))
    DBOS.launch()
    result: dict[str, Any] = DBOS.retrieve_workflow(handle.workflow_id).get_result()
    assert result["outcome"] == "done"
    assert ["fallbacks" in c for c in dying.creates] == [before]
    # turn 2 is held to what was reserved; a reservation for two attempts sets no limit on a setting of one
    assert ["fallbacks" in c for c in resumed.creates] == [before and after, after, after]


def _until_turn_2_is_calling(env: Env) -> None:
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        row = env.conn.execute("SELECT state FROM call_intents WHERE call_key = %s", (f"{RUN_ID}:1:2",)).fetchone()
        env.conn.commit()
        if row == ("calling",):
            return
        time.sleep(0.05)
    raise AssertionError("turn 2 was never called")
