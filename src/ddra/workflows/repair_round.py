"""One repair round as a DBOS workflow: install, see the failure, let the agent work, return the patch.

Kill it anywhere and DBOS resumes it: finished model turns and test runs come back from the record, the
canonical tree is rebuilt from the same base plus the same recorded edits, and no finished turn is paid twice.
The round rebuilds its own checkout and install snapshot if they were wiped (it may be recovered before its
parent), and charges its budget from the run's usage rows, so a call paid again after a crash still counts. A call
that was paid but killed before its usage row was written stays counted through its call intent, at its reserved
worst case (intent_step, storage/call_intents.py): both the run's cap and the daily cap see it.

Before each model call a recorded step reserves that call's worst case (reserve_steps.py) and checks the optional
spend caps across runs (all runs, the account, the repo). The model step reads the run's cap and those caps
again on every attempt, so a round recovered after a crash cannot keep paying for the same call
(storage/replay_check.py); a refusal there ends the round as over budget. A round a daily cap stopped has outcome
`budget` like one that used up the run's own budget, and `reason` `daily_cap`, which the run then ends with.
A model outage is waited out durably (durable_retry.py); an error the API request itself raised is taken as
unpaid and leaves no usage row, so a retry charges nothing twice (model_retry.py). A request the client gave up
on after its timeout is not taken as unpaid: it gets a usage row at its reserved worst case, and the round
reserves again and retries it once; a second timeout ends the round (agent/loop.py).
"""

import base64
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from dbos import DBOS

from ddra.agent import loop
from ddra.agent.budget import FIXED_CALL_USD, Budget, BudgetExceededError
from ddra.agent.prompt import task_message
from ddra.core.failpoints import failpoint
from ddra.ecosystems.python.project_metadata import WRITE_FAILED_MARK
from ddra.ecosystems.python.sdists import NEEDS_BUILD_MARK
from ddra.sandbox.canonical_tree import CanonicalTree
from ddra.sandbox.checks import CheckResult
from ddra.storage.spend_scope import DAILY_CAP
from ddra.workflows import durable_retry, turns
from ddra.workflows.recovery_limit import MAX_RECOVERY_ATTEMPTS
from ddra.workflows.reserve_steps import reserve_call_step
from ddra.workflows.round_rebuild import check_same_tree, ensure_snapshot, ensure_source
from ddra.workflows.round_steps import (
    begin_round_step,
    check_step,
    install_step,
    intent_step,
    model_turn_step,
    pin_tree_step,
    spent_step,
)
from ddra.workflows.step_trace import bind_run


@dataclass(frozen=True)
class RoundSpec:
    run_id: str
    repo_dir: str
    snapshot_dir: str
    image: str
    test_cmd: str
    package: str
    old_version: str
    new_version: str
    round_no: int = 1
    repo: str | None = None  # where repo_dir came from; None: read from the run's row (repo, initial head)
    head_sha: str | None = None
    max_usd: float | None = None  # None: the runtime's limits, recorded when the round begins
    max_llm_calls: int | None = None
    max_tool_calls: int | None = None
    unpriced_call_usd: float = FIXED_CALL_USD  # recorded for a call no price applies to (the round then stops)
    ecosystem: str = "npm"  # npm | uv | pip: the prompt and tool texts (ecosystems.dispatch)
    sdists: list[list[object]] = field(default_factory=list)  # Python: source builds allowed (unchanged from base)


def _result(data: dict[str, Any]) -> CheckResult:
    return CheckResult(data["exit_code"], data["output_tail"], data["duration_s"], data["timed_out"])


def _budget(spec: RoundSpec, begun: dict[str, Any]) -> Budget:
    return Budget(
        max_usd=spec.max_usd if spec.max_usd is not None else begun["max_usd"],
        max_llm_calls=spec.max_llm_calls if spec.max_llm_calls is not None else begun["max_llm_calls"],
        max_tool_calls=spec.max_tool_calls if spec.max_tool_calls is not None else begun["max_tool_calls"],
        worst_case_call_usd=spec.unpriced_call_usd,  # unused: every call reserves its own worst case
        spent_usd=begun["spent_usd"],  # earlier rounds of this run count against the same cap
    )


def _install_reason(tail: str) -> str | None:
    """A failed Python install's own reason, from the marks sandbox.python_sandbox leaves in the recorded output."""
    if WRITE_FAILED_MARK in tail:  # the packages installed; writing the project's name and version did not work
        return "metadata_write_failed"
    return "needs_build" if NEEDS_BUILD_MARK in tail else None  # a package with no wheel is refused, not built


@DBOS.workflow(max_recovery_attempts=MAX_RECOVERY_ATTEMPTS)
def repair_round(spec_data: dict[str, Any]) -> dict[str, Any]:
    spec = RoundSpec(**spec_data)
    bind_run(spec.run_id)  # recovered on its own, before its parent, it still traces into the run's file
    # It asks GitHub for the repo's installation and its account: retried through a GitHub outage like the other
    # GitHub reads.
    begun = durable_retry.github(lambda: begin_round_step(spec.run_id, spec.repo, spec.head_sha))
    ensure_source(spec.repo_dir, begun["repo"], begun["head_sha"])
    tree = CanonicalTree.from_dir(Path(spec.repo_dir))
    check_same_tree(tree, pin_tree_step(tree.base_digest()))
    installed = durable_retry.sandbox(
        lambda: install_step(spec.run_id, spec.repo_dir, spec.image, spec.snapshot_dir, spec.sdists)
    )
    if installed["exit_code"] != 0 or installed["snapshot"] is None:
        return {
            "outcome": "install_failed",
            "detail": installed["output_tail"],
            "reason": _install_reason(installed["output_tail"]),
        }
    ensure_snapshot(tree, run_id=spec.run_id, image=spec.image, snapshot=installed["snapshot"], sdists=spec.sdists)
    tree.deps_snapshot = Path(installed["snapshot"])
    counter = {"checks": 0}

    def run_check() -> CheckResult:
        counter["checks"] += 1
        check_no = counter["checks"]
        return _result(
            durable_retry.sandbox(lambda: check_step(tree, spec.run_id, check_no, spec.image, spec.test_cmd))
        )

    before = run_check()
    if before.passed:
        return {"outcome": "nothing_to_fix", "detail": "visible tests already pass on the bump"}
    failpoint("round.after_first_check")
    budget = _budget(spec, begun)
    run_total = {"usd": budget.spent_usd}
    reserved: dict[int, float] = {}  # per turn: the worst case its reservation priced, for its call intent
    attempts: dict[int, int | None] = {}  # per turn: the model attempts that covers (None: an older record, both)

    refused_by = {"daily_cap": False}  # a daily cap, not the run's own budget, refused the next call

    def reserve_usd(messages: list[dict[str, Any]]) -> float:
        turn_no = sum(1 for m in messages if m.get("role") == "assistant") + 1  # the call this reserves for
        call_key = f"{spec.run_id}:{spec.round_no}:{turn_no}"
        room = budget.max_usd - budget.spent_usd
        got = reserve_call_step(messages, spec.run_id, call_key, room, begun["repo"], begun.get("account_id"))
        if not got["allowed"]:
            refused_by["daily_cap"] = bool(got.get("daily_cap"))  # older records have no mark: agent_budget, as then
            cap, whose = got["day_cap"], got.get("cap_label") or "all runs"  # older records have no label
            raise BudgetExceededError(f"next call could pass the ${cap:.2f} spend cap of {whose} in 24 hours")
        reserved[turn_no] = float(got["usd"])
        attempts[turn_no] = got.get("attempts")
        return reserved[turn_no]

    def call_model(turn_no: int, messages: list[dict[str, Any]]) -> Any:
        call_key = f"{spec.run_id}:{spec.round_no}:{turn_no}"
        intent_step(spec.run_id, call_key, reserved.get(turn_no, spec.unpriced_call_usd))
        recorded = durable_retry.model(
            lambda: model_turn_step(
                spec.run_id,
                spec.round_no,
                turn_no,
                messages,
                spec.unpriced_call_usd,
                spec.ecosystem,
                run_cap_usd=budget.max_usd,
                repo=begun["repo"],
                account_id=begun.get("account_id"),
                attempts=attempts.get(turn_no),
            )
        )
        if "refused" in recorded:  # the caps, read again by this attempt, had no room: nothing was called
            refused_by["daily_cap"] = bool(recorded.get("daily_cap"))
            raise BudgetExceededError(f"next call could pass {recorded['refused']}")
        if not recorded["priced"]:
            budget.stop(f"no price for model {recorded['turn']['model']!r}: stopped before spending more")
        # Charge what the run's usage rows say, not this turn's price: a call paid twice across a crash counts twice.
        run_total["usd"] = spent_step(spec.run_id)
        return turns.from_dict(recorded["turn"])

    result = loop.run_round(
        first_message=task_message(
            package=spec.package,
            old=spec.old_version,
            new=spec.new_version,
            test_cmd=spec.test_cmd,
            failure=before.output_tail,
            nonce=begun["nonce"],
        ),
        tree=tree,
        call_model=call_model,
        run_check=run_check,
        budget=budget,
        cost_of=lambda _turn: run_total["usd"] - budget.spent_usd,
        nonce=begun["nonce"],
        reserve_usd=reserve_usd,
    )
    outcome, final_text = result.outcome, result.final_text
    if budget.stopped is not None:  # an unpriced call ends the round as over budget, even on a final turn
        outcome, final_text = "budget", budget.stopped
    capped = refused_by["daily_cap"] and outcome == "budget" and budget.stopped is None
    patch = tree.patch()
    return {
        "outcome": outcome,
        **({"reason": DAILY_CAP} if capped else {}),  # pr_workflow ends the run with it
        "final_text": final_text,
        "turns": result.turns,
        "checks": counter["checks"],
        "usd": round(budget.spent_usd, 6),
        "tool_log": result.tool_log,
        "refused_edits": result.refused_edits,
        # Always present from this code on, empty or not: pr_workflow reads its presence as "this round's record
        # knows the declared-removal and text-rule routes" (an older record has no key and keeps the old routes).
        "declared": result.declared,
        "patch_sha256": patch.patch_sha256,
        "patch": {p: base64.b64encode(c).decode() for p, c in patch.files.items()},
        "spec": asdict(spec),
    }
