"""The durable steps of a repair round: its start (source, nonce, limits), dependency install, one model turn,
the run's spend, one test run.

Everything else in the round is deterministic and is rebuilt on replay from these recorded outputs.
"""

import secrets
import uuid
from pathlib import Path
from typing import Any

import anthropic
from dbos import DBOS

from ddra.agent.pricing import UnpricedModelError
from ddra.agent.provider import within_attempts
from ddra.core.failpoints import failpoint
from ddra.ecosystems import dispatch
from ddra.github.retry import transient_retry
from ddra.sandbox import checks
from ddra.sandbox.canonical_tree import CanonicalTree
from ddra.storage import call_intents, replay_check, runs, spend
from ddra.storage.db import Conn
from ddra.workflows import model_errors, runtime, turns
from ddra.workflows.db_retry import with_db
from ddra.workflows.durable_retry import ModelRefusedError, ModelUnavailableError
from ddra.workflows.model_refusal import concerns_account
from ddra.workflows.model_retry import TRANSIENT_MODEL_ERRORS, call_with_retry
from ddra.workflows.step_trace import annotate, traced
from ddra.workflows.usage import record_usage, run_spent_usd


@DBOS.step()
@traced
@transient_retry
def begin_round_step(run_id: str, repo: str | None, head_sha: str | None) -> dict[str, Any]:
    """Recorded once, so a replay sees the same values: where the source comes from, the prompt nonce,
    the runtime's budget limits, what the run had already spent when this round began, and its account."""
    rt = runtime.current()
    run, spent, recorded = with_db(
        rt.database_url,
        lambda conn: (runs.get(conn, run_id), run_spent_usd(conn, run_id), runs.recorded_account(conn, run_id)),
    )
    if repo is None and run is not None:
        repo = run.repo
    if head_sha is None and run is not None:
        head_sha = run.initial_head_sha
    # The account whose installation holds the repo, kept on the run row once (an account's cap counts by it). A
    # later round uses the recorded one and asks GitHub nothing. A lookup that fails raises: the round does not
    # start without knowing whose cap it spends.
    account_id = recorded
    if account_id is None and repo is not None and (found := rt.account_of(repo)) is not None:
        account_id = found if run is None else with_db(rt.database_url, lambda c: runs.record_account(c, run_id, found))
    return {
        "account_id": account_id,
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
        "output_tail": tree.masked_output(result.output_tail),
        "snapshot": str(tree.deps_snapshot) if tree.deps_snapshot else None,
    }


@DBOS.step()
@traced
def intent_step(run_id: str, call_key: str, usd: float) -> None:
    """Before the paid call, in its own recorded step: the call's worst case goes on the books
    (storage/call_intents.py), so a kill between the call and its usage row cannot drop it. Safe to repeat."""
    with_db(
        runtime.current().database_url,
        lambda conn: call_intents.open_intent(conn, call_key=call_key, run_id=run_id, usd=usd),
    )


@DBOS.step()
@traced
def model_turn_step(
    run_id: str,
    round_no: int,
    turn_no: int,
    messages: list[dict[str, Any]],
    unpriced_usd: float,
    ecosystem: str = "npm",
    run_cap_usd: float | None = None,
    repo: str | None = None,
    account_id: int | None = None,
    attempts: int | None = None,
) -> dict[str, Any]:
    """One paid call and its usage row. `priced` is False when no price applies: the row then carries
    `unpriced_usd` (the round's worst case per call), never $0, and the round stops spending. `ecosystem` picks the
    system prompt and tool texts (dispatch.agent_text; npm's are SYSTEM and TOOLS, unchanged).

    Every attempt, a replay or a recovery included, reads the caps again before the call: the run's own
    (`run_cap_usd`) and the daily caps of all runs, the run's account (`account_id`) and its repo
    (`repo`). Over any of them, the step returns {"refused": why, "daily_cap": whether a daily cap refused} and
    calls nothing (storage/replay_check.py).

    `attempts`: the model attempts the call's reservation covers. The call makes no more, whatever
    DDRA_MODEL_FALLBACK says by now."""
    rt = runtime.current()
    system, tools = dispatch.agent_text(ecosystem)
    call_key = f"{run_id}:{round_no}:{turn_no}"
    # This attempt's token: a replay after a kill gets a new one, and the unsettled earlier attempt is then counted
    # as an orphaned call at its worst case (storage/call_intents.py).
    attempt = uuid.uuid4().hex
    caps = rt.spend_caps_for(repo, account_id)

    def begin(conn: Conn) -> replay_check.Refused | None:
        return replay_check.begin_checked(
            conn,
            call_key=call_key,
            run_id=run_id,
            attempt=attempt,
            usd=unpriced_usd,
            run_cap=run_cap_usd,
            caps=caps,
        )

    refused = with_db(rt.database_url, begin)  # before the call: an exit here replays without paying
    if refused is not None:
        annotate(refused=refused.why)
        return {"refused": refused.why, "daily_cap": refused.daily}
    provider = within_attempts(rt.provider, attempts)
    try:
        turn = call_with_retry(lambda: provider.complete(system=system, tools=tools, messages=messages))
        model_errors.note(turn)
    except Exception as exc:
        if _not_billed(exc):  # an error from the API request itself, taken as unpaid (model_retry.py): the intent
            # holds room again for the retry
            with_db(rt.database_url, lambda conn: call_intents.release(conn, call_key=call_key, attempt=attempt))
        # Anything else may come after the API answered (reading the reply): the attempt stays 'calling', counted at
        # its reservation, and a retry's new attempt books it as an orphaned call.
        if concerns_account(
            exc
        ):  # the key, the credit or the model id: before the transient check, a spend cap is a 429
            raise ModelRefusedError(type(exc).__name__) from None
        if isinstance(exc, TRANSIENT_MODEL_ERRORS):  # the round waits durably and calls this step again
            raise ModelUnavailableError(type(exc).__name__) from None
        raise
    failpoint("round.before_usage_recorded")  # paid, no row yet: the replay pays again; the intent keeps this one
    requested = getattr(rt.provider, "model", None)
    try:
        usd, priced, version = rt.prices.turn_cost(turn, requested=requested), True, rt.prices.version
    except UnpricedModelError:
        usd, priced, version = unpriced_usd, False, f"{rt.prices.version}:unpriced"
    # Fixed before the retried block: a commit whose answer was lost, then a retry, must write the same row.
    request_id = turn.request_id or f"local:{uuid.uuid4().hex}"

    def write(conn: Conn) -> None:
        record_usage(
            conn, call_key=call_key, request_id=request_id, run_id=run_id, turn=turn, usd=usd, pricing_version=version
        )
        spend.settle(conn, call_key)  # its usage row now counts toward the daily cap
        call_intents.settle(conn, call_key=call_key, attempt=attempt)  # and toward the run's, instead of the intent

    # No time limit here: an exit would leave this step unrecorded, and its replay would pay for the call again.
    with_db(rt.database_url, write, wait_s=None)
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


def _not_billed(exc: BaseException) -> bool:
    """Raised by the API request itself (a status error, a lost or timed-out connection): no answer was read."""
    return isinstance(exc, anthropic.APIError)


@DBOS.step()
@traced
def spent_step(run_id: str) -> float:
    """The run's total spend from its usage rows: this, not the recorded turns, is what the budget charges."""
    return with_db(runtime.current().database_url, lambda conn: run_spent_usd(conn, run_id))


@DBOS.step()
@traced
def check_step(tree: CanonicalTree, run_id: str, check_no: int, image: str, command: str) -> dict[str, Any]:
    result = checks.run_check(tree, run_id=run_id, check_no=check_no, image=image, command=command)
    annotate(check_no=check_no, exit_code=result.exit_code, timed_out=result.timed_out, duration_s=result.duration_s)
    return {
        "exit_code": result.exit_code,
        "output_tail": tree.masked_output(result.output_tail),
        "duration_s": result.duration_s,
        "timed_out": result.timed_out,
    }
