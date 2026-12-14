"""The durable steps of a repair round: its start (source, nonce, limits), dependency install, one model turn,
the run's spend, one test run.

Everything else in the round is deterministic and is rebuilt on replay from these recorded outputs.
"""

import secrets
import uuid
from pathlib import Path
from typing import Any

from dbos import DBOS

from ddra.agent.pricing import UnpricedModelError
from ddra.core.failpoints import failpoint
from ddra.ecosystems import dispatch
from ddra.sandbox import checks
from ddra.sandbox.canonical_tree import CanonicalTree
from ddra.storage import runs, spend
from ddra.storage.db import connect
from ddra.workflows import runtime, turns
from ddra.workflows.durable_retry import ModelUnavailableError
from ddra.workflows.model_retry import TRANSIENT_MODEL_ERRORS, call_with_retry
from ddra.workflows.step_trace import annotate, traced
from ddra.workflows.usage import record_usage, run_spent_usd


@DBOS.step()
@traced
def begin_round_step(run_id: str, repo: str | None, head_sha: str | None) -> dict[str, Any]:
    """Recorded once, so a replay sees the same values: where the source comes from, the prompt nonce,
    the runtime's budget limits, and what the run had already spent when this round began."""
    rt = runtime.current()
    with connect(rt.database_url) as conn:
        run = runs.get(conn, run_id)
        spent = run_spent_usd(conn, run_id)
    if repo is None and run is not None:
        repo = run.repo
    if head_sha is None and run is not None:
        head_sha = run.initial_head_sha
    return {
        "repo": repo,
        "head_sha": head_sha,
        "nonce": secrets.token_hex(16),
        "max_usd": rt.budget_usd_per_run,
        "max_llm_calls": rt.max_llm_calls,
        "max_tool_calls": rt.max_tool_calls,
        "spent_usd": spent,
    }


@DBOS.step()
@traced
def pin_tree_step(digest: str) -> str:
    """Returns the digest of the tree the round first saw; on replay, the recorded one, to compare against."""
    return digest


@DBOS.step()
@traced
def install_step(
    run_id: str, repo_dir: str, image: str, snapshot_dir: str, sdists: list[list[object]] | None = None
) -> dict[str, Any]:
    tree = CanonicalTree.from_dir(Path(repo_dir))
    result = checks.install_run(tree, run_id=run_id, image=image, snapshot_dir=Path(snapshot_dir), sdists=sdists or ())
    annotate(exit_code=result.exit_code, timed_out=result.timed_out, duration_s=result.duration_s)
    return {
        "exit_code": result.exit_code,
        "output_tail": result.output_tail,
        "snapshot": str(tree.deps_snapshot) if tree.deps_snapshot else None,
    }


@DBOS.step()
@traced
def model_turn_step(
    run_id: str,
    round_no: int,
    turn_no: int,
    messages: list[dict[str, Any]],
    unpriced_usd: float,
    ecosystem: str = "npm",
) -> dict[str, Any]:
    """One paid call and its usage row. `priced` is False when no price applies: the row then carries
    `unpriced_usd` (the round's worst case per call), never $0, and the round stops spending. `ecosystem` picks the
    system prompt and tool texts (dispatch.agent_text; npm's are SYSTEM and TOOLS, unchanged)."""
    rt = runtime.current()
    system, tools = dispatch.agent_text(ecosystem)
    try:
        turn = call_with_retry(lambda: rt.provider.complete(system=system, tools=tools, messages=messages))
    except TRANSIENT_MODEL_ERRORS as exc:  # unpaid; the round waits durably and calls this step again
        raise ModelUnavailableError(type(exc).__name__) from None
    failpoint("round.before_usage_recorded")  # paid, no row yet: the replay pays again and only that call is counted
    requested = getattr(rt.provider, "model", None)
    try:
        usd, priced, version = rt.prices.turn_cost(turn, requested=requested), True, rt.prices.version
    except UnpricedModelError:
        usd, priced, version = unpriced_usd, False, f"{rt.prices.version}:unpriced"
    with connect(rt.database_url) as conn:
        record_usage(
            conn,
            call_key=f"{run_id}:{round_no}:{turn_no}",
            request_id=turn.request_id or f"local:{uuid.uuid4().hex}",
            run_id=run_id,
            turn=turn,
            usd=usd,
            pricing_version=version,
        )
        spend.settle(conn, f"{run_id}:{round_no}:{turn_no}")  # its usage row now counts toward the daily cap
    failpoint("round.after_model_call")  # paid and counted, step not recorded: the replay pays and counts again
    u = turn.usage
    annotate(
        model=turn.model,
        stop_reason=turn.stop_reason,
        input_tokens=u.input_tokens,
        output_tokens=u.output_tokens,
        cache_read_tokens=u.cache_read_tokens,
        cache_write_tokens=u.cache_write_tokens,
        usd=round(usd, 6),
        priced=priced,
        tool_calls=len(turn.tool_calls),
    )
    return {"turn": turns.to_dict(turn), "usd": usd, "priced": priced}


@DBOS.step()
@traced
def spent_step(run_id: str) -> float:
    """The run's total spend from its usage rows: this, not the recorded turns, is what the budget charges."""
    with connect(runtime.current().database_url) as conn:
        return run_spent_usd(conn, run_id)


@DBOS.step()
@traced
def check_step(tree: CanonicalTree, run_id: str, check_no: int, image: str, command: str) -> dict[str, Any]:
    result = checks.run_check(tree, run_id=run_id, check_no=check_no, image=image, command=command)
    annotate(check_no=check_no, exit_code=result.exit_code, timed_out=result.timed_out, duration_s=result.duration_s)
    return {
        "exit_code": result.exit_code,
        "output_tail": result.output_tail,
        "duration_s": result.duration_s,
        "timed_out": result.timed_out,
    }
