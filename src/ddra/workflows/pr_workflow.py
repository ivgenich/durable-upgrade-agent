"""The whole pull request, as one durable workflow. It never merges: the last state hands over to a human.

load (fork and update-bot checks) -> PREFLIGHT (checkout, lockfile/scripts gates) -> REPAIRING (child round) ->
VERIFYING (base / head / head+patch from scratch + integrity and risk gates + the release-notes edge inputs, evidence
only) -> the PR read again (closed or moved during the repair: no proposal) -> AWAITING_APPROVAL (approve_first; some
findings are a warning in the proposal, verification/warnings.py) -> PUBLISHING (one commit, reconciled) ->
AWAITING_CI -> AWAITING_REVIEW -> APPROVED_AWAITING_HUMAN_MERGE
"""

import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

from dbos import DBOS, SetWorkflowID
from dbos._error import DBOSAwaitedWorkflowMaxRecoveryAttemptsExceeded

from ddra.approval import evidence_card
from ddra.approval.decision import STALE_AUTHOR, STALE_COMMENTS, STALE_HEAD_MOVED, STALE_NOT_OPEN, STALE_PROPOSAL
from ddra.core import failpoints
from ddra.core.states import State
from ddra.ecosystems import dispatch
from ddra.ecosystems.npm import runner_record
from ddra.ecosystems.npm.test_runner import Runner as NpmRunner
from ddra.github.retry import TRANSIENT
from ddra.publish.publisher import NOT_READ_AGAIN
from ddra.sandbox.checks import CheckResult
from ddra.security.risk_rules import Bump
from ddra.storage.db_errors import is_connection_loss
from ddra.verification import declared, npm_compare, outcomes, warnings
from ddra.verification.verify import Decision, decide
from ddra.workflows import auto_route, durable_retry, error_reasons, push_route, runtime
from ddra.workflows import pr_steps as s
from ddra.workflows.durable_retry import OutageError
from ddra.workflows.recovery_limit import EXCEEDED_REASON, PR_RUN_MAX_RECOVERY_ATTEMPTS
from ddra.workflows.repair_round import repair_round
from ddra.workflows.run_steps import ended_state
from ddra.workflows.step_trace import bind_run
from ddra.workflows.waits import wait_for

log = logging.getLogger(__name__)
APPROVAL_DEADLINE_S = 7 * 24 * 3600.0
CI_DEADLINE_S = 6 * 3600.0
REVIEW_DEADLINE_S = 14 * 24 * 3600.0
PUBLISH_UNKNOWN_DEADLINE_S = 24 * 3600.0  # keep reconciling an unclear publish this long, then hand over
PUBLISH_BACKOFF_S = (30.0, 60.0, 120.0, 300.0, 900.0)
MERGEABLE_READS = 3  # PR reads while GitHub still computes `mergeable` (null), before deciding without it
MERGEABLE_RETRY_S = 3.0


def _work_dir(run_id: str) -> Path:
    return runtime.current().work_dir / run_id.replace(":", "_").replace("/", "_")


def _end(run_id: str, state: State, reason: str, **data: Any) -> dict[str, Any]:
    """Record the ending. The work folder is removed by pr_run afterwards: a hand-over comment still reads it."""
    s.transition_step(run_id, state.value, reason, data or None)
    return {"state": state.value, "reason": reason, **data}


def _superseded(run_id: str, repo: str, number: int, reason: str, **data: Any) -> dict[str, Any]:
    """End this run and give the PR's current head its own run: its webhook was consumed as a wake for this one."""
    result = _end(run_id, State.SUPERSEDED, reason, **data)
    successor = durable_retry.github(lambda: s.successor_step(repo, number, run_id))
    if successor is not None:
        with SetWorkflowID(successor):
            DBOS.start_workflow(pr_run, successor)
    return {**result, "successor": successor}


def _verdict(base: dict[str, Any], head: dict[str, Any], patched: dict[str, Any], findings: list[str]) -> Decision:
    """The verdict on the three recorded runs. `findings`: the ones that block (warnings.split), gates and per-test
    outcomes together (_outcome_codes)."""
    return decide(base=_check(base), head=_check(head), patched=_check(patched), findings=findings)


def _outcome_codes(
    base: dict[str, Any],
    head: dict[str, Any],
    patched: dict[str, Any],
    test_cmd: str,
    ecosystem: str | None = None,
    npm_runner: NpmRunner | None = None,
    removals: dict[str, str] | None = None,
    new_routes: bool = False,
) -> list[str] | None:
    """The per-test comparison's codes, or None when the run has no reporter of ours (Python: from the command;
    npm: from the recorded Runner, as verification.npm_outcomes decides). `removals`: the agent's declared
    removals, resolved against the base report (verification.declared). npm always uses npm_compare: no npm
    check had a report before the switch was turned on, so no older record replays with another comparison, and
    a base with no report falls back to the old check there. `new_routes` (the round's record has `declared`) is
    kept for the callers."""
    del new_routes
    if not outcomes.reported(test_cmd, ecosystem, npm_runner):
        return None
    compare = npm_compare.compare if ecosystem == "npm" else outcomes.compare
    return [c for c, _ in compare(base.get("outcomes"), head.get("outcomes"), patched.get("outcomes"), removals)]


def _check(d: dict[str, Any]) -> CheckResult:
    return CheckResult(d["exit_code"], d["output_tail"], d["duration_s"], d["timed_out"], outcomes=d.get("outcomes"))


@DBOS.workflow(max_recovery_attempts=PR_RUN_MAX_RECOVERY_ATTEMPTS)
def pr_run(run_id: str) -> dict[str, Any]:
    """Any unexpected error ends the run, so one bug can never block its PR forever: FAILED before anything was
    written to the branch, NEEDS_HUMAN after (FAILED would free the PR for a second write). Whatever the ending, a
    posted proposal comment is then edited to state it (outcome_steps.py); with no proposal, a NEEDS_HUMAN or
    FAILED ending gets a hand-over comment of its own (handover_steps.py, _hand_over)."""
    posted: dict[str, Any] = {}  # filled when the proposal comment is posted (also on replay, from the record)
    seen: dict[str, Any] = {}  # how far the run got, for the hand-over (filled again on replay, like `posted`)
    outage = False
    try:
        result = _pr_run(run_id, posted, seen)
    except Exception as exc:
        if isinstance(exc, DBOSAwaitedWorkflowMaxRecoveryAttemptsExceeded):
            # The repair round passed its recovery limit (recovery_limit.py). Only this run can say so: the drainer
            # would see a workflow that ended on an error.
            reason, outage = EXCEEDED_REASON, False
        elif type(exc).__module__.startswith("dbos"):
            raise  # cancellation, replay divergence: the drainer's reaper marks them
        else:
            reason, outage = _error_reason(exc)
        # The traceback names our code, not secrets (tokens and keys never go into exception messages).
        log.exception("run %s: %s; ending the run", run_id, reason)
        ended = s.fail_step(run_id, reason, str(exc)[:500])
        # fail_step reports the run's real ending, also when it had ended before. A None (no such run, or an output
        # recorded by an older fail_step that returned None for "already ended") is re-read here, never assumed.
        result = ended or ended_state(run_id) or {"state": "UNKNOWN", "reason": reason}
    if _hand_over_due(posted, seen, result, outage):
        _hand_over(run_id, seen, result)
    s.cleanup_step(run_id, str(_work_dir(run_id)))
    _report_outcome(run_id, posted, result)
    return result


def _error_reason(exc: Exception) -> tuple[str, bool]:
    """(reason code, whether it was an outage). An outage that outlasted the durable retries has its own reason, and
    so does a lost database connection that escaped a step: most step database blocks wait one out
    (workflows/db_retry.py) and exit the process through the crash guard when it lasts, but a few cannot be run
    twice (the proposal post holds its lock connection across the GitHub write). A repo or a setup ddra cannot work
    with has a reason of its own too (error_reasons.py). Anything else is a bug. An outage
    gets no hand-over comment: it is the operator's trouble, not the maintainer's, and must not read as a bug."""
    if isinstance(exc, OutageError):
        return exc.reason, True
    if is_connection_loss(exc):
        return "database_unavailable", True
    if (known := error_reasons.reason_for(exc)) is not None:
        return known.value, False
    return f"internal_error:{type(exc).__name__}", False


def _hand_over_due(posted: dict[str, Any], seen: dict[str, Any], result: dict[str, Any], outage: bool) -> bool:
    """A hand-over comment only when the PR would otherwise hear nothing useful from us: no proposal (that one is
    edited instead), both trees checked out (earlier endings are PR-load or checkout trouble: the operator's, not
    the maintainer's), nothing pushed or being pushed, a NEEDS_HUMAN or FAILED ending with a reason, and not an
    outage (GitHub, Docker or the model down: posting would be noise, and during a GitHub outage it fails anyway)."""
    return (
        "comment_id" not in posted
        and "head_dir" in seen
        and not seen.get("publishing")
        and result.get("state") in ("NEEDS_HUMAN", "FAILED")
        and bool(result.get("reason"))
        and not outage
    )


def _hand_over(run_id: str, seen: dict[str, Any], result: dict[str, Any]) -> None:
    """Post the hand-over comment: at most one per run (ledger row + our marker on GitHub). Never changes the
    ending itself."""
    try:
        for delay in (*durable_retry.OUTAGE_DELAYS_S, None):  # an unclear post is tried again after durable sleeps
            status = s.handover_comment_step(
                run_id,
                seen["repo"],
                seen["number"],
                result["state"],
                result["reason"],
                seen["head_dir"],
                seen.get("patch"),
                seen.get("notice", ""),
            )
            if status != "UNKNOWN" or delay is None:
                return
            DBOS.sleep(delay)
    except Exception as exc:
        if type(exc).__module__.startswith("dbos"):
            raise
        log.warning("run %s: could not post the hand-over comment (%s)", run_id, type(exc).__name__)


def _report_outcome(run_id: str, posted: dict[str, Any], result: dict[str, Any]) -> None:
    """Close the proposal on GitHub with the run's ending. Never changes the ending itself."""
    if "comment_id" not in posted or result.get("state") in (None, "UNKNOWN"):
        return
    try:
        for delay in (*durable_retry.OUTAGE_DELAYS_S, None):  # an unclear edit is tried again after durable sleeps
            status = s.outcome_comment_step(
                run_id,
                posted["repo"],
                posted["comment_id"],
                result["state"],
                result.get("reason", ""),
                result.get("commit"),
            )
            if status != "UNKNOWN" or delay is None:
                return
            DBOS.sleep(delay)
    except Exception as exc:
        if type(exc).__module__.startswith("dbos"):
            raise
        log.warning("run %s: could not write the outcome comment (%s)", run_id, type(exc).__name__)


def _verify_checks(
    run_id: str, base_dir: str, head_dir: str, patch: dict[str, str], test_cmd: str, sdists: list[list[object]]
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Base, head and head+patch from scratch. Docker being down (a Mac with Docker Desktop quit) is waited out
    durably; when Docker is up, the steps recorded are the same as before."""

    def check(key: str, tree_dir: str, edits: dict[str, str], label: str) -> dict[str, Any]:
        return durable_retry.sandbox(
            lambda: s.verify_check_step(f"{run_id}:{key}", tree_dir, edits, test_cmd, run_id, label, sdists)
        )

    return (
        check("base", base_dir, {}, "base"),
        check("head", head_dir, {}, "head"),
        check("patched", head_dir, patch, "patched"),
    )


def _pr_run(run_id: str, posted: dict[str, Any], seen: dict[str, Any]) -> dict[str, Any]:
    bind_run(run_id)  # this run's step spans go to its own trace file
    rt = runtime.current()
    pr = durable_retry.github(lambda: s.load_pr_step(run_id))
    repo, number = pr["repo"], pr["pr"]
    if pr.get("refused"):  # a fork's branch or a human's PR: ddra-serve and ddra-live never start one (R1-02)
        return _end(run_id, State.NEEDS_HUMAN, pr["refused"])
    if pr["state"] != "open":
        return _end(run_id, State.CANCELLED, "pr_not_open")
    if pr["head"] != pr["initial_head"]:
        return _superseded(run_id, repo, number, "head_moved_before_start")

    s.transition_step(run_id, State.PREFLIGHT.value)
    work = _work_dir(run_id)
    base_dir = durable_retry.github(lambda: s.checkout_step(repo, pr["base_sha"], str(work / "base")))
    head_dir = durable_retry.github(lambda: s.checkout_step(repo, pr["head"], str(work / "head")))
    if s.needs_work_folders(run_id):  # a replay after the work folder was wiped rebuilds it
        s.ensure_checkout(repo, pr["base_sha"], base_dir)
        s.ensure_checkout(repo, pr["head"], head_dir)
    seen.update(repo=repo, number=number, head_dir=head_dir)
    pre = durable_retry.github(lambda: s.preflight_step(repo, pr["base_ref"], base_dir, head_dir))
    if pre["findings"]:
        details = {"details": pre["details"]} if pre.get("details") else {}  # Python: the file each one is about
        return _end(run_id, State.NEEDS_HUMAN, pre["findings"][0], findings=pre["findings"], **details)
    bumps = [Bump(*b) for b in pre["bumps"]]
    if not bumps:
        return _end(run_id, State.NEEDS_HUMAN, "no_bump_in_lockfile")

    s.transition_step(run_id, State.REPAIRING.value, None, {"advisory": pre["advisory"]})
    bump = bumps[0]
    ecosystem = pre.get("ecosystem", "npm")  # outputs recorded before Python support have none: npm
    test_cmd = pre.get("test_cmd") or dispatch.test_cmd(ecosystem)  # the repo's own, from .github/ddra.toml
    sdists = pre.get("sdists", [])  # source builds allowed: unchanged from base (ecosystems.python.sdists)
    npm_runner = runner_record.from_record(pre.get("npm_runner"))  # detected on base and recorded; else None
    round_result = repair_round(
        {
            "run_id": run_id,
            "repo_dir": head_dir,
            "snapshot_dir": str(work / "deps"),
            "image": rt.image,
            "test_cmd": test_cmd,
            "package": bump.package,
            "old_version": bump.from_version,
            "new_version": bump.to_version,
            "ecosystem": ecosystem,
            "sdists": sdists,
        }
    )
    if round_result["outcome"] == "nothing_to_fix":
        return _end(run_id, State.NEEDS_HUMAN, "tests_pass_in_sandbox")  # red CI is likely infra or secrets
    if round_result.get("reason"):  # e.g. needs_build: a Python package with no wheel
        return _end(run_id, State.NEEDS_HUMAN, round_result["reason"])
    if round_result["outcome"] != "done":
        return _end(run_id, State.NEEDS_HUMAN, f"agent_{round_result['outcome']}")
    patch: dict[str, str] = round_result["patch"]
    if not patch:
        return _end(run_id, State.NEEDS_HUMAN, "agent_made_no_change")
    seen["patch"] = patch

    checked = outcomes.status(test_cmd, ecosystem, npm_runner)  # recorded: a script runner gets no per-test check
    s.transition_step(run_id, State.VERIFYING.value, None, {"test_outcomes": checked} if checked else None)
    notice = outcomes.NOTICES.get(checked or "", "")  # a script runner, or (npm) a coverage wrapper
    seen["notice"] = notice
    base_res, head_res, patched = _verify_checks(run_id, base_dir, head_dir, patch, test_cmd, sdists)
    bump_rows = [[b.package, b.from_version, b.to_version] for b in bumps]
    gates = s.gates_step(
        base_dir,
        head_dir,
        patch,
        bump_rows,
        run_id,
        round_result["patch_sha256"],
        round_result.get("refused_edits", []),
    )
    # The release-notes edge-input gate (workflows/edge_steps.py): evidence for the card. It never ends the run and
    # never changes the route under approve_first; under `auto` the auto rule reads its recorded state (ddra-10).
    # Always called, so the steps keep their order; a run that already goes to a person installs nothing there.
    # Only bump_rows[0], the bump the round repaired, is checked.
    to_person = not _check(patched).passed or bool(warnings.block_under_every_policy(gates["findings"]))
    edge = durable_retry.sandbox(
        lambda: s.edge_inputs_step(run_id, base_dir, head_dir, str(work), patch, bump_rows[0], ecosystem, to_person)
    )
    # A base run with no passing test checks nothing (outcomes.after_base): read from the recorded base check, no
    # new step, so no APPLICATION_VERSION bump (the policy step below is the first value that depends on it).
    route_status = outcomes.after_base(checked, base_res.get("outcomes"), ecosystem)
    if route_status != checked and route_status in outcomes.NOTICES:  # no passing base test; npm: no base report
        notice = seen["notice"] = outcomes.NOTICES[route_status]
    # The off-by-default auto rule (workflows/auto_route.py): None, and no step, unless DDRA_PUSH_POLICY=auto and
    # DDRA_AUTO_RULE=pristine_canary are both set. A default run calls the policy step as before.
    policy, rule = auto_route.route(
        rt,
        run_id=run_id,
        route_status=route_status,
        ecosystem=ecosystem,
        test_cmd=test_cmd,
        head_dir=head_dir,
        patch=patch,
        sdists=sdists,
        base=base_res,
        head=head_res,
        deciding=s.deciding_check_step,
        policy_step=s.policy_step,
        edge_state=edge["state"],
        repo=repo,
    )
    # Why `auto` was not followed: for the proposal and the audit row only (text, never the route), so it is read
    # from the settings here. The hand-over keeps seen["notice"]: it posts no proposal and pushes nothing.
    not_auto = (
        push_route.reason(rt.push_policy_for(repo), route_status, rule) if policy == push_route.APPROVE_FIRST else None
    )
    # Declared removals (verification.declared) and the text rules that warn only next to a clean per-test check
    # route by this code only when the round's recorded output has `declared` (a round recorded before them has
    # none): from recorded outputs alone, so a replay takes the same route. See dbos_setup.py, ddra-9 notes.
    recorded = round_result.get("declared")
    known, unknown_ids = declared.resolve(recorded, base_res.get("outcomes"))
    codes = _outcome_codes(base_res, head_res, patched, test_cmd, ecosystem, npm_runner, known, recorded is not None)
    shown = declared.places(known, unknown_ids, base_res.get("outcomes"), patched.get("outcomes"))
    rules_status = route_status if recorded is not None else None
    # Under approve_first, a finding the approver can judge from the diff is a warning in the proposal instead.
    findings, warned = warnings.split(gates["findings"], [*gates["where"], *shown], policy, rules_status, codes)
    verdict = _verdict(base_res, head_res, patched, findings)
    if verdict.verdict != "accept":
        ignored: dict[str, Any] = {"declared_unknown": unknown_ids} if unknown_ids else {}
        return _end(run_id, State.NEEDS_HUMAN, verdict.reasons[0], reasons=list(verdict.reasons), **ignored)
    sha256 = round_result["patch_sha256"]

    if policy != push_route.AUTO:  # any value but a recorded `auto` takes the approval route (fails closed)
        # The repair can take many minutes: a PR closed, merged or pushed to meanwhile gets no proposal (R3-04).
        # (Under `auto`, _publish_blocker reads the PR before the push.)
        now = durable_retry.github(lambda: s.pr_head_step(repo, number))
        if now["state"] != "open":
            return _end(run_id, State.CANCELLED, "pr_closed_during_repair", merged=bool(now.get("merged")))
        if now["head"] != pr["head"]:
            return _superseded(run_id, repo, number, "head_moved_during_repair")
        audit: dict[str, Any] = {"warnings": warned} if warned else {}
        if not_auto:
            audit["policy_route"] = not_auto
        if route_status != checked:  # VERIFYING recorded `per_test` before the base run showed no passing test
            audit["test_outcomes"] = route_status
        s.transition_step(run_id, State.AWAITING_APPROVAL.value, None, audit or None)
        summary = round_result["final_text"]
        proposal_notice = f"{notice} {push_route.notice(not_auto)}".strip() if not_auto else notice
        card = evidence_card.build(  # from recorded step outputs only, so a replay builds the same card
            base=base_res,
            head=head_res,
            patched=patched,
            gate_findings=gates["findings"],
            outcome_status=route_status,
            outcome_codes=codes,
            warned={str(w.get("code")) for w in warned},
            pr_head=now["head"],
            edge=edge,
            other_bumps=len(bumps) - 1,
        )
        comment_id = durable_retry.github(
            lambda: s.post_proposal_step(
                repo, number, run_id, sha256, head_dir, patch, summary, proposal_notice, warned, card=card
            )
        )
        posted.update(repo=repo, comment_id=comment_id)
        decided = wait_for(
            lambda: _decided(repo, number, comment_id, sha256, pr["head"]),
            poll_s=rt.wait_poll_s,
            deadline_s=APPROVAL_DEADLINE_S,
        )
        if decided is None:
            return _end(run_id, State.NEEDS_HUMAN, "approval_timeout")
        if decided["kind"] == "rejected":
            return _end(run_id, State.NEEDS_HUMAN, "rejected_by_human", by=decided["by"])
        if decided["kind"] == "stale":
            return _stale(run_id, repo, number, decided["reason"])

    if (blocked := _publish_blocker(repo, number)) is not None:
        return _end(run_id, *blocked)
    approval: dict[str, Any] = {"approved_by": None, "policy": policy}  # the auto rule: no person approved
    if policy != push_route.AUTO:
        # R1-03: read the decision again right before the push: same hash, a writer now, the PR head unchanged, and
        # no later reject. A retry after an unclear write reads it again too (_publish, `recheck`).
        again = durable_retry.github(
            lambda: s.decision_step(repo, number, posted["comment_id"], sha256, pr["head"], True, APPROVAL_DEADLINE_S)
        )
        if again["kind"] == "rejected":
            return _end(run_id, State.NEEDS_HUMAN, "rejected_by_human", by=again["by"])
        if again["kind"] == "stale":
            return _stale(run_id, repo, number, again["reason"])
        if again["kind"] != "approved":
            return _end(run_id, State.NEEDS_HUMAN, "approval_withdrawn", detail=again["reason"])
        approval = {
            "approved_by": again["by"],
            "approved_by_id": again.get("by_id"),  # None in a decision recorded before v0.7.0
            "approval": again["reason"],  # the comment's id
            "rereads_kept": True,  # each later read that finds an approval has an audit row of its own (v0.8.0)
        }
    seen["publishing"] = True  # from here a commit may land: a "not pushed" hand-over could be false
    # Who approved which patch, in the audit trail: the comment on GitHub can be edited or deleted later.
    s.transition_step(run_id, State.PUBLISHING.value, None, {**approval, "patch_sha256": sha256})
    recheck = None
    if policy != push_route.AUTO:  # every retry of an unclear write reads the approval again (ddra-11)

        def recheck() -> dict[str, Any]:
            return s.decision_step(
                repo, number, posted["comment_id"], sha256, pr["head"], True, APPROVAL_DEADLINE_S, run_id
            )

    headline = f"Fix code for {bump.package} {bump.to_version}"
    pub = _publish(run_id, repo, pr["branch"], pr["head"], patch, headline, recheck)
    if pub["status"] == "WITHDRAWN":
        return _end(run_id, State.NEEDS_HUMAN, "approval_withdrawn_during_publish", detail=pub["reason"])
    if pub["status"] == "STALE":  # the PR was closed (or its branch deleted), or the proposal, during the push
        return _stale(run_id, repo, number, pub["reason"])
    if pub["status"] == "REJECTED":
        return _superseded(run_id, repo, number, "branch_moved")
    if pub["status"] == "UNKNOWN":
        return _end(run_id, State.NEEDS_HUMAN, "publish_unknown", detail=pub["reason"])
    if pub["status"] != "CONFIRMED":
        return _end(run_id, State.NEEDS_HUMAN, f"publish_{pub['reason']}")
    ours = pub["sha"]

    s.transition_step(run_id, State.AWAITING_CI.value, None, {"commit": ours})
    pre = pr["head"]  # GitHub updates the PR head asynchronously: right after our push it may still show this
    ci = wait_for(lambda: _ci_done(repo, number, ours, pre), poll_s=rt.wait_poll_s, deadline_s=CI_DEADLINE_S)
    if ci is None:
        return _end(run_id, State.NEEDS_HUMAN, "ci_timeout")
    if ci["state"] == "closed":
        return _end(run_id, State.CANCELLED, "pr_closed", commit=ours)
    if ci["state"] == "moved":
        return _superseded(run_id, repo, number, "head_moved", commit=ours)
    if ci["state"] == "auto_merge":  # armed after our push: GitHub may merge before a human reviews (THREAT_MODEL)
        return _end(run_id, State.NEEDS_HUMAN, "auto_merge_enabled", commit=ours)
    if ci["state"] == "merge_conflict":  # no CI because GitHub cannot run it on a conflicting PR
        return _end(run_id, State.NEEDS_HUMAN, "merge_conflict", commit=ours)
    if ci["state"] == "none":  # nothing registered for our commit after the settle pause: nothing to wait for
        unknown = {"mergeable": "unknown"} if ci.get("mergeable") == "unknown" else {}  # conflict not ruled out
        return _end(run_id, State.NEEDS_HUMAN, "no_ci", commit=ours, **unknown)
    if ci["state"] != "success":
        return _end(run_id, State.NEEDS_HUMAN, "ci_failed", failing=ci.get("failing", []))

    s.transition_step(run_id, State.AWAITING_REVIEW.value)
    proposal_id = posted.get("comment_id")  # None under a recorded `auto`: no review counts
    review = wait_for(
        lambda: _reviewed(repo, number, ours, pre, proposal_id), poll_s=rt.wait_poll_s, deadline_s=REVIEW_DEADLINE_S
    )
    if review == "approved":
        return _end(run_id, State.APPROVED_AWAITING_HUMAN_MERGE, "review_approved", commit=ours)
    if review == "closed":
        return _end(run_id, State.CANCELLED, "pr_closed", commit=ours)
    if review == "moved":
        return _superseded(run_id, repo, number, "head_moved", commit=ours)
    if review == "auto_merge":
        return _end(run_id, State.NEEDS_HUMAN, "auto_merge_enabled", commit=ours)
    return _end(run_id, State.NEEDS_HUMAN, "changes_requested" if review else "review_timeout")


def _publish_blocker(repo: str, number: int) -> tuple[State, str] | None:
    """Why not to push now, read fresh before the push. GitHub auto-merge on the PR would merge our commit as soon
    as CI is green, with no human review of the PR: we hand over instead of pushing (and do not switch it off for
    the maintainer, which would need a write and override their choice). A PR with merge conflicts gets no CI from
    GitHub, so a push would only end as no_ci: we hand over before pushing. Still unknown after MERGEABLE_READS
    reads, we push as before: the CI wait reads it again before it would end no_ci. A PR whose bot was taken off the
    operator's list gets no push, on the `auto` route too, where no approval is read."""
    current = _mergeable_known(lambda: durable_retry.github(lambda: s.pr_head_step(repo, number)))
    if current["state"] != "open":
        return State.CANCELLED, "pr_closed"
    if not current.get("author_ok", True):  # no key: recorded before the check existed, replayed as it was
        return State.NEEDS_HUMAN, "not_a_bump_pr"
    if current.get("auto_merge"):
        return State.NEEDS_HUMAN, "auto_merge_enabled"
    if current.get("conflict"):  # GitHub would run no CI on our commit: the conflict is a human's to resolve
        return State.NEEDS_HUMAN, "merge_conflict"
    return None


def _mergeable_known(read: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    """Read the PR, and again after a durable pause while GitHub still computes `mergeable` (conflict None), at
    most MERGEABLE_READS reads. Returns the last read; its `conflict` may still be None."""
    pull = read()
    for _ in range(MERGEABLE_READS - 1):
        if pull.get("conflict", False) is not None:  # a read without the key (a stub) counts as known
            break
        DBOS.sleep(MERGEABLE_RETRY_S)
        pull = read()
    return pull


def _stale(run_id: str, repo: str, number: int, detail: str) -> dict[str, Any]:
    """Why the proposal went stale decides the ending (the STALE_* strings in approval/decision.py)."""
    if detail.startswith(STALE_NOT_OPEN):
        return _end(run_id, State.CANCELLED, "pr_closed", detail=detail)
    if detail.startswith(STALE_PROPOSAL):
        return _end(run_id, State.NEEDS_HUMAN, "proposal_missing", detail=detail)
    if detail.startswith(STALE_AUTHOR):
        return _end(run_id, State.NEEDS_HUMAN, "not_a_bump_pr", detail=detail)
    if detail.startswith(STALE_COMMENTS):
        return _end(run_id, State.NEEDS_HUMAN, "too_many_comments", detail=detail)
    return _superseded(run_id, repo, number, "stale_before_push", detail=detail)


def _publish(
    run_id: str,
    repo: str,
    branch: str,
    head: str,
    patch: dict[str, str],
    headline: str,
    recheck: Callable[[], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """An UNKNOWN outcome is never an ending: sleep durably and reconcile again until it is certain, or the cap.
    publish_step itself reads the PR before every write and answers STALE when it is closed, its branch is deleted or
    its bot was taken off the list; that ends the loop under every policy.

    `recheck` reads the approval again (the approver's write access and list included) before each retry:
    - a reject, or an approval that no longer counts, stops the retries: {"status": "WITHDRAWN"};
    - a closed PR or a missing proposal stops the writes. Every later retry only reconciles (write=False) and reads
      the approval no more (_after_gone): our commit found goes the CONFIRMED way; a branch read in full without
      it is {"status": "STALE"}, ended as before the push (_stale); a reconcile GitHub did not answer goes on,
      until the 24-hour cap ends the run `publish_unknown`, which says a commit may have landed;
    - a moved head does not stop them: the earlier write may have moved it. That retry only reconciles
      (write=False), since the read stopped before the comments: the publisher confirms our commit, refuses a
      branch someone else moved, or, if the branch is back on the expected head, the next retry reads again;
    - no answer from GitHub does not either, but that retry only reconciles (write=False): it recognises a commit
      that landed and never writes unread. The retries go on until a read succeeds, the write is certain, or the
      24-hour cap ends the run `publish_unknown`."""
    pub = s.publish_step(run_id, repo, branch, head, patch, headline)
    started: float | None = None
    tries = 0
    gone: str | None = None  # why the PR or the proposal is gone, once a read said so: no write after that
    while pub["status"] == "UNKNOWN":
        now = s.now_step()
        started = now if started is None else started
        if now - started >= PUBLISH_UNKNOWN_DEADLINE_S:
            return pub if gone is None else {**pub, "reason": f"{pub.get('reason')}; then {gone}"}
        DBOS.sleep(max(PUBLISH_BACKOFF_S[min(tries, len(PUBLISH_BACKOFF_S) - 1)], pub.get("retry_after_s") or 0.0))
        tries += 1
        write = True
        if gone is None and recheck is not None:
            again = _read_again(recheck)
            if again is not None and again["kind"] in ("rejected", "pending"):
                return {"status": "WITHDRAWN", "sha": None, "reason": f"{again['kind']}: {again['reason']}"}
            if again is not None and again["kind"] == "stale" and not again["reason"].startswith(STALE_HEAD_MOVED):
                gone = str(again["reason"])  # our unclear write may have landed before: reconcile only, from now on
            # Write only after a read that shows the approval. A moved head (the read stops before the comments) or
            # no answer: reconcile only.
            write = again is not None and again["kind"] == "approved"
        if gone is not None:
            pub = s.publish_step(run_id, repo, branch, head, patch, headline, False)
            if (done := _after_gone(pub, gone)) is not None:
                return done
            continue
        pub = s.publish_step(run_id, repo, branch, head, patch, headline, write)
    return pub


def _after_gone(pub: dict[str, Any], gone: str) -> dict[str, Any] | None:
    """A reconcile-only answer after the PR closed or the proposal went: None to reconcile again (GitHub did not
    answer, so a commit may have landed); STALE when the branch was read in full without our commit (on the
    expected head, or moved by someone else); else the answer itself (CONFIRMED, STALE, or a NEEDS_HUMAN such as
    `commit_removed`, which must not be hidden behind the PR's state)."""
    status = pub["status"]
    if status == "UNKNOWN":
        return {"status": "STALE", "sha": None, "reason": gone} if pub.get("reason") == NOT_READ_AGAIN else None
    if status == "REJECTED":
        return {"status": "STALE", "sha": None, "reason": gone}
    return pub


def _read_again(recheck: Callable[[], dict[str, Any]]) -> dict[str, Any] | None:
    """The approval read again, or None when GitHub did not answer this time."""
    try:
        return recheck()
    except TRANSIENT:
        return None


def _decided(repo: str, number: int, comment_id: int, sha256: str, head: str) -> dict[str, Any] | None:
    try:
        d = s.decision_step(repo, number, comment_id, sha256, head, False, APPROVAL_DEADLINE_S)
    except TRANSIENT:
        return None  # GitHub unreachable for a while: still pending, the next poll tries again
    return None if d["kind"] == "pending" else d


def _ci_done(repo: str, number: int, ours: str, pre_push: str) -> dict[str, Any] | None:
    failpoints.failpoint("pr.waiting_ci")
    try:
        pull = s.pr_head_step(repo, number)
        if pull["state"] != "open":
            return {"state": "closed"}
        if pull["head"] == pre_push:
            return None  # our push has not shown on the PR yet
        if pull["head"] != ours:
            return {"state": "moved"}
        if pull.get("auto_merge"):
            return {"state": "auto_merge"}
        ci = s.ci_step(repo, ours)
        if ci["state"] in ("success", "none"):
            # Not yet: a check that registers late would read as "all green" (or "no CI") now. Read again after a
            # durable pause (always taken, so the recorded step sequence does not depend on the configured length).
            DBOS.sleep(runtime.current().ci_settle_s)
            ci = s.ci_step(repo, ours)
        if ci["state"] == "none":
            # GitHub runs no CI on a PR with merge conflicts. Our push made GitHub compute `mergeable` again, so the
            # read above may show it unknown: read the PR fresh (and again while unknown) before deciding no_ci.
            fresh = _mergeable_known(lambda: s.pr_head_step(repo, number))
            if fresh.get("conflict"):
                return {"state": "merge_conflict"}
            if fresh.get("conflict", False) is None:
                return {**ci, "mergeable": "unknown"}
    except TRANSIENT:
        return None
    return ci if ci["state"] in ("success", "failure", "none") else None


def _reviewed(repo: str, number: int, ours: str, pre_push: str, proposal_id: int | None = None) -> str | None:
    try:
        pull = s.pr_head_step(repo, number)
        if pull["state"] != "open":
            return "closed"
        if pull["head"] == pre_push:
            return None  # our push has not shown on the PR yet
        if pull["head"] != ours:
            return "moved"
        if pull.get("auto_merge"):
            return "auto_merge"
        state = s.review_step(repo, number, ours, proposal_id)
    except TRANSIENT:
        return None
    return None if state == "none" else state
