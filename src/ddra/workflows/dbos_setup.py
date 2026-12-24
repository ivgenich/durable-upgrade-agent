"""DBOS configuration. The application version is pinned: a deploy that changes workflow code bumps it.

Executor ids, and why they matter. DBOS marks every workflow with the executor (process) running it, and on
launch a process recovers the PENDING workflows of its own executor id. With the default id ("local") for
everyone, a second process started against the same database would "recover" - run a second copy of - every
workflow the first process is still running.

So each process claims an executor slot: a Postgres session advisory lock on "ddra-executor:<name>:<n>", held
on a connection kept open for the life of the process, for the lowest free n. The slot's executor id is
"<name>-<n>". A second live process finds slot 0 locked and takes slot 1: a different id, so it recovers none
of the first's workflows. When a process dies, Postgres drops its lock with its connection; the next process
gets the freed slot, the same executor id, and DBOS recovers that dead executor's workflows at launch. (A
process waits up to TAKEOVER_GRACE_S for slot 0 before taking a higher one, since Postgres may take a moment
to drop a killed process's lock.)

The service runs as one instance per database (slot 0): app/instance_lock.py refuses a second ddra-serve. A dead
executor whose slot is never reclaimed keeps its workflows PENDING until a process takes that slot again or someone
calls DBOS.recover_workflows(["<name>-1"]); the drainer's reaper does that for every executor whose slot it finds free
(dead_executors below). An explicit DBOS__VMID in the environment overrides all of this.

ddra-live has slots of its own (LIVE_SLOTS), so it never takes the service's slot and the service's runs with it. Both
launch under one DBOS application name (app_owner.py). ddra-live checks its slot every LIVE_WATCH_S and exits when it is
lost or a check gives no answer in SLOT_CHECK_TIMEOUT_S. The service recovers a dead ddra-live's workflows only once it
has seen the slot free for LIVE_GRACE_S, which is longer than those two together.

Holding the slot. The lock connection (storage/lock_conn.py) sets TCP keepalives on both ends, so a dead path on an
idle connection is noticed in about a minute instead of hours, and tcp_user_timeout (Linux clients only) ends a
send that is never acknowledged. The service also runs a watch (start_slot_watch, from the drainer): every
SLOT_WATCH_S it checks the connection still answers and pg_locks still shows our lock. If not, Postgres has
released the slot and another process may take the same executor id and recover our running workflows, so this
process exits at once (a second copy of a workflow could write to GitHub twice). The supervisor restarts it and it
claims a slot again.
"""

import logging
import os
import re
import threading
import time
from collections.abc import Callable, Iterable
from typing import Any

import psycopg
from dbos import DBOSConfig

from ddra.core import hard_exit
from ddra.storage.lock_conn import connect_for_lock

# ddra-4: durable outage retries, per-call reservation step, outcome comment, CI settle read
# ddra-5: reservation under the daily cap, settle read for "no checks", auto-merge read in the waits, outcome retry
# ddra-6: PR re-reads while GitHub computes `mergeable` (before the push, and before ending no_ci)
# ddra-7: Python test outcomes (recorded check outputs gain `outcomes`, with the runner check's verdict), the
#         `test_outcomes` status on VERIFYING, the script-runner notice, plus everything merged with ddra-6
# ddra-8: a hand-over comment step when a run ends before any proposal; the work folder is removed once, after
#         it (no longer inside each ending)
# ddra-9: load_pr_step returns `refused` (fork or non-bot PR ends the run); gates_step returns findings plus where
#         they are, policy_step moves before the verdict, and under approve_first expected_value_changed is a
#         proposal warning (post_proposal_step takes `warnings`); a PR read before the proposal (closed or moved
#         during the repair: no proposal); a lost database connection that escapes a step ends the run
#         `database_unavailable` with no hand-over; the round's new intent_step before each paid call (and the
#         model step's attempt bookkeeping); a decision_step re-read right before the push (`last_wins`);
#         untouched_importer warns like expected_value_changed (out_of_scope_edit and every other finding block
#         under both policies, verification/warnings.py). In-flight ddra-8 runs
#         are retired by the reaper (FAILED workflow_version_retired), as for every bump.
#         Later within ddra-9 (no bump): policy_step takes the run's test_outcomes and records `approve_first` for
#         `auto` without a per-test check (workflows/push_route.py). The recorded values are unchanged, so earlier
#         ddra-9 code would also follow a recorded `approve_first`; a run that recorded `auto` before this keeps it.
#         Later within ddra-9 (no bump): policy_step gets `not_available_no_base_tests` instead of `per_test` when
#         the recorded base check has no passing test (outcomes.after_base), so `auto` records `approve_first`. No
#         step is added or moved and the value comes from a recorded output: a run that recorded its policy keeps
#         it. npm preflight outputs gain `npm_runner`; an older output without it reads as no runner, and npm
#         per-test checks are off (verification.npm_outcomes), so no npm path changes.
#         Later within ddra-9 (no bump): the declare_removed_test tool and the routes that make test_removed_declared
#         and (next to a clean per-test check) test_skip_added, test_file_deleted and process_exit_added warnings
#         under approve_first. The tool runs in memory in the round (no step); the round's output always has
#         `declared` now, and pr_workflow uses the new routes only when it is there. A round recorded by older code
#         has no key, so its replay keeps the old route; a round recorded by this code gives the new route on every
#         replay. No step is added or moved. npm uses npm_compare only for such a round too. A rollback to older
#         code of a run this code sent to approval fails closed: its replay hits a DBOS step mismatch at _end.
#         Later within ddra-9 (no bump): `auto` is turned off for every ecosystem. policy_step records
#         `approve_first` for `auto` whatever the test_outcomes, and the audit's policy_route is
#         `auto_disabled_forgeable_checks` (a test file can forge the pytest report: workflows/push_route.py). No step
#         is added or moved and the recorded values are the same two plain policy values, so earlier ddra-9 code
#         would also follow a recorded `approve_first`. A run that recorded `auto` before this change and has not
#         pushed yet replays `auto`: its recorded policy_step output is followed. A run that had not reached its
#         policy step records `approve_first`, as a fresh run does.
#         Later within ddra-9 (no bump): the proposal and hand-over markers name the run row's random instance id
#         (repair_runs.instance_id), and review_step counts only reviews GitHub dated after the proposal (it takes
#         the proposal's comment id; with none, a recorded `auto`, no review counts). Step names, order and
#         recorded values are unchanged. A run that recorded its proposal keeps that comment id on replay. A run
#         that posted with the old marker but crashed before the step was recorded posts a new proposal and needs
#         a new approval (fails closed).
#         Later within ddra-9 (no bump): the npm per-test check is on (verification/npm_outcomes.py). Checks of an
#         npm repo with a supported runner carry `outcomes` and `results_from_workers`; VERIFYING records
#         `per_test`, `not_available_coverage_wrapper` for nyc/c8, or `not_available_script_runner` for any other
#         npm repo (it recorded nothing before), each with its notice. No step is added or moved. npm always uses
#         npm_compare, and a base check with no report (one recorded before this change, or an older runner)
#         gives no per-test finding and the status `not_available_no_base_report`, so an npm run in flight replays
#         the verdict it had: only the proposal notice text can differ for a proposal not yet posted. A report on
#         base but not on head or head + patch is `npm_report_missing`, a proposal warning (never a block).
#         After a check with no report, later checks of the run in that process skip the guarded attempt
#         (sandbox/checks.py, _NO_REPORT): steps already recorded replay their output, and a new step after a
#         restart tries the guarded run once more, which changes cost only, never pass or fail.
#         Later within ddra-9 (no bump): the auto rule (verification/auto_rule.py), off by default. With
#         DDRA_AUTO_RULE=off (the default) or any policy but `auto`, no step is added and policy_step gets the same
#         single argument, so every default run replays as before. With DDRA_PUSH_POLICY=auto and
#         DDRA_AUTO_RULE=pristine_canary, a run that passes auto_rule.precheck adds one step,
#         deciding_check_step, after gates_step and before policy_step, and policy_step gets the rule's result as
#         a second argument. Changing either setting while such a run is in flight makes its replay hit a DBOS
#         step mismatch before any push (fails closed; tests/integration/test_auto_rule_replay.py, both ways).
# ddra-10: edge_inputs_step (workflows/edge_steps.py), after gates_step and before the policy step, on every run
#         that reaches verification: the release-notes edge-input gate, evidence for the proposal's card. Its
#         recorded state never changes the route under approve_first; with DDRA_PUSH_POLICY=auto and
#         DDRA_AUTO_RULE=pristine_canary, a state other than PASSED or NOT RUN sends the run to a person before the
#         deciding run (auto_rule.edge_inputs). Docker being down is waited out (durable_retry.sandbox, so a retry
#         adds DBOS.sleep steps as for the other sandbox steps). In-flight ddra-9 runs are retired by the reaper, as
#         for every bump.
#         Later within ddra-10 (no bump): the reaper's notice, a new workflow (workflows/notice_workflow.py). pr_run
#         and repair_round keep their steps and their order, so every recorded run replays as before. A retired
#         run's notice runs under the version that retired it, never inside the old run's workflow.
# ddra-11: per-repository settings and isolation (core/repo_settings.py, docs/SETTINGS.md). Every retry of an
#         unclear publish reads the approval again before it writes (decision_step before each later
#         publish_step), so the step order changes. Also: begin_round_step records the run's account id;
#         policy_step, reserve_call_step and model_turn_step take the run's repo (and account, run cap) as new
#         arguments; reserve_call_step's output gains `cap_label`; model_turn_step reads the caps again on every
#         attempt and may record {"refused": why} instead of a turn (the round then ends `budget`). In-flight
#         ddra-10 runs are retired by the reaper (FAILED workflow_version_retired) and each gets the reaper's
#         notice on its PR, as for every bump.
#         Later within ddra-11 (no bump): durable_retry.sandbox also waits out NetworkPoolExhaustedError (Docker's
#         network address pools used up during an install), and the edge-input step raises it instead of recording
#         INCONCLUSIVE. Steps and their order are unchanged when nothing fails. A step that failed this way before
#         the change recorded a plain EgressError (or the edge step's INCONCLUSIVE output), and its replay reads
#         that record, so it takes the path it took then. The active-run limit (app/drainer.py,
#         storage/admission.py) changes no workflow code: it only decides when a run's workflow starts.
#         Later within ddra-11 (no bump): expected_value_changed also covers an assertion whose tested side changed
#         (security/expected_rewritten.py). It runs inside gates_step, whose output keeps its shape: a recorded
#         gates_step replays the findings it had, and no step is added or moved.
#         Later within ddra-11 (no bump): gates_step's `where` may hold `patch_edits_only_tests` entries, a note for
#         the approver that is never in `findings` (security/tests_only.py). A gates_step recorded before has none,
#         so its replay shows no note; older code that replays a new record ignores the entries. The route is the
#         same either way.
#         Later within ddra-11 (no bump): a Python install also writes the project's own name and version into the
#         venv (sandbox/python_metadata.py). It runs inside install_step, the base check's install and the rebuild
#         after a restart, whose outputs keep their shape; no step is added or moved. A recorded install replays
#         as it was; only a rebuild made after the change has the metadata.
#         Later within ddra-11 (no bump): the npm write rule protects more files (ecosystems/npm/config_refs.py). No
#         step is added or moved. Recorded model turns and test runs replay in the same order. An edit of a file that is
#         protected now is refused when its turn is replayed, so the round reports a protected edit and the run ends
#         with a person. A round that finished keeps its patch: a check not yet recorded refuses the file (FAILED
#         internal_error:PolicyError, nothing pushed); once every check is recorded the run goes on as before, to a
#         person's approval under approve_first.
#         Later within ddra-11 (no bump): `where` may also hold `patch_edits_test_helper` entries
#         (security/helper_edits.py), a note of the same shape, handled like `patch_edits_only_tests` above.
#         The hand-over step reads the npm search's limit from the checkout itself, so no recorded output changes.
#         Later within ddra-11 (no bump): publish_step reads the PR before each write, inside the step, and has one
#         more answer, STALE (the PR closed, its branch deleted, or its bot off the list). pr_workflow already ended
#         on a STALE of its own, so no step is added or moved. A publish_step recorded before never holds it, and one
#         recorded as an error replays that error. decision_step has one more `stale` reason (too many comments),
#         with its ending in _stale; older code that replays it ends the run SUPERSEDED, with no push. Some errors
#         end a run with a reason of their own (workflows/error_reasons.py), through the steps internal_error takes.
#         Later within ddra-11 (no bump): pr_run's recovery limit is 200, not the round's 20 (recovery_limit.py).
#         DBOS reads the limit from the decorator at each start, so a recorded run takes the new one. When the
#         awaited round is past its limit, pr_run ends the run through fail_step where it re-raised before: a
#         workflow that re-raised there ended ERROR and is never replayed, so no recorded run reaches the new call.
#         Later within ddra-11 (no bump): the model is not shown secrets (core/secret_paths.py, core/secret_text.py).
#         Tool results are worked out again on a replay, but only the next, not yet recorded model call reads them:
#         recorded turns replay as they were. No file the model may edit is among the files it may no longer read
#         (tests/unit/test_secret_text.py), and an edit is applied to the unmasked text, so replayed edits give the
#         same patch. One exception: a recorded edit whose old text held a token is refused now. The round's own
#         answer is recorded once it ends, so this meets only a round in flight, whose patch is then checked again.
#         Check outputs recorded from now on are masked inside their step; their shape is the same.
#         Later within ddra-11 (no bump): decision_step's answer also holds `by_id`, and the PUBLISHING transition
#         carries who approved (an argument of transition_step, which answers as before). No step is added or moved.
#         A decision recorded before has no `by_id`: the audit row then holds None. Older code ignores the key.
#         Later within ddra-11 (no bump): the read before a retry of the push also writes an audit row (one
#         more argument, the same answer), and the PUBLISHING transition's audit row says so. No step is added or moved.
#         Later within ddra-11 (no bump): a daily cap's refusal ends the run `daily_cap`, not `agent_budget`.
#         reserve_call_step's refusal and model_turn_step's refusal gain a `daily_cap` mark, and the round's output then
#         has `reason`, which pr_run already ends a run with. No step is added or moved. A refusal or a round recorded
#         before has no mark, so it ends `agent_budget` as it did. Older code ignores the marks and follows `reason`.
#         The admission also holds a waiting run while a cap is full (storage/cap_room.py): no workflow code.
#         Later within ddra-11 (no bump): reserve_call_step's output gains `attempts` and model_turn_step takes it as an
#         argument, so a call never bills more attempts than its recorded reservation covers when DDRA_MODEL_FALLBACK
#         changes between the two. No step is added or moved. A reservation recorded before has no `attempts`: the
#         fallback was always on then, so it covers both attempts, and None sets no limit. Older code ignores the key.
#         Later within ddra-11 (no bump): a model call refused for the key, the credit or the model id raises
#         ModelRefusedError inside model_turn_step (workflows/model_refusal.py), where the API's own error type was
#         raised before. Neither is retried by durable_retry.model, so both end the round at the same step, and pr_run
#         goes to fail_step: no hand-over comment for the new error. A step or a round that recorded the old type
#         replays it and ends internal_error:<type>, with its hand-over, as before. A spend-cap 429 recorded as
#         ModelUnavailableError replays its sleeps; the next attempt that is not recorded raises the new error. v0.7.0
#         cannot read a recorded ModelRefusedError; only a run between that record and its end could meet it.
#         Later within ddra-11 (no bump): verify_check_step adds the check's image to its evidence row, for the signed
#         approval record (attest/). Its recorded output is as before, and no step is added or moved. A replayed step
#         writes no row, so a check recorded before has no image, and the record then says so. Older code ignores it.
APPLICATION_VERSION = "ddra-11"
MAX_SLOTS = 64
TAKEOVER_GRACE_S = 5.0
SLOT_WATCH_S = 30.0
SLOT_CHECK_TIMEOUT_S = 30.0  # a connection that hangs counts as lost
LIVE_SLOTS = "ddra-live"
LIVE_WATCH_S = 10.0
LIVE_GRACE_S = 120.0

log = logging.getLogger(__name__)

_held: dict[tuple[str, str], tuple[psycopg.Connection[Any], str]] = {}  # (database_url, name) -> (lock conn, id)


def executor_id(database_url: str, name: str) -> str:
    """This process's executor id: DBOS__VMID if set, else the lowest free advisory-lock slot (see above)."""
    if vmid := os.environ.get("DBOS__VMID"):
        return vmid
    key = (database_url, name)
    if key in _held and not _held[key][0].closed:
        return _held[key][1]  # the same process configuring DBOS again keeps its slot
    # Keepalives on both ends and tcp_user_timeout (storage/lock_conn.py): a dead path is noticed in about a minute.
    conn = connect_for_lock(database_url, f"ddra-executor-{name}")
    deadline = time.monotonic() + TAKEOVER_GRACE_S
    while True:
        slot = _lowest_free_slot(conn, name)
        # A higher slot only after the grace period: a process killed a moment ago may still hold slot 0 until
        # Postgres notices its connection is gone, and its restart should get the same id back to recover it.
        if slot == 0 or (slot is not None and time.monotonic() >= deadline):
            _held[key] = (conn, f"{name}-{slot}")
            return _held[key][1]
        if slot is not None:
            conn.execute("SELECT pg_advisory_unlock(hashtext(%s))", (_lock_name(name, slot),))
        if slot is None and time.monotonic() >= deadline:
            conn.close()
            raise RuntimeError(
                f"all {MAX_SLOTS} executor slots for {name} are taken: is the service running many times?"
            )
        time.sleep(0.1)


def _lock_name(name: str, slot: int) -> str:
    return f"ddra-executor:{name}:{slot}"


def _lowest_free_slot(conn: psycopg.Connection[Any], name: str) -> int | None:
    """Lock and return the lowest free slot, or None."""
    for slot in range(MAX_SLOTS):
        row = conn.execute("SELECT pg_try_advisory_lock(hashtext(%s))", (_lock_name(name, slot),)).fetchone()
        if row and row[0]:
            return slot
    return None


def _slot_of(name: str, executor: str) -> int | None:
    found = re.fullmatch(rf"{re.escape(name)}-(\d+)", executor)
    return int(found.group(1)) if found and int(found.group(1)) < MAX_SLOTS else None


def slot_held(conn: psycopg.Connection[Any], name: str, slot: int) -> bool:
    """Does this session still hold the slot's advisory lock? (pg_locks splits the bigint key in classid/objid.)"""
    row = conn.execute(
        "SELECT EXISTS (SELECT 1 FROM pg_locks WHERE locktype = 'advisory' AND pid = pg_backend_pid() AND granted"
        " AND objsubid = 1 AND ((classid::bigint << 32) | objid::bigint) = hashtext(%s)::bigint)",
        (_lock_name(name, slot),),
    ).fetchone()
    return bool(row and row[0])


def _die(message: str) -> None:
    # os._exit, not sys.exit: no cleanup that could keep running workflows going under a lost executor id. Through
    # hard_exit, so the crash guard counts it.
    hard_exit.die(message)


def _slot_lost(conn: psycopg.Connection[Any], name: str, slot: int, timeout_s: float) -> str | None:
    """Why the slot counts as lost, or None. The question runs on a thread: on a hung connection it never returns."""
    answer: list[str | None] = []

    def ask() -> None:
        try:
            answer.append(None if slot_held(conn, name, slot) else "pg_locks no longer shows the lock")
        except psycopg.Error as exc:
            answer.append(f"{type(exc).__name__}: {exc}")

    thread = threading.Thread(target=ask, name="ddra-slot-check", daemon=True)
    thread.start()
    thread.join(timeout_s)
    return answer[0] if answer else f"no answer in {timeout_s:.0f} s"


def start_slot_watch(
    database_url: str,
    name: str = "ddra",
    *,
    interval_s: float = SLOT_WATCH_S,
    timeout_s: float = SLOT_CHECK_TIMEOUT_S,
    on_lost: Callable[[str], None] = _die,
) -> threading.Event | None:
    """Watch this process's slot from a daemon thread. Returns an event that stops the watch (None: no slot held,
    e.g. DBOS__VMID is set). `on_lost` defaults to logging and terminating the process."""
    held = _held.get((database_url, name))
    if held is None:
        return None
    conn, executor = held
    slot = _slot_of(name, executor)
    if slot is None:
        return None
    stop = threading.Event()

    def watch() -> None:
        while not stop.wait(interval_s):
            why = _slot_lost(conn, name, slot, timeout_s)
            if why is not None and not stop.is_set():
                on_lost(f"executor slot {executor} lost ({why}); exiting so no other process runs our workflows too")
                return

    threading.Thread(target=watch, name=f"ddra-slot-watch-{executor}", daemon=True).start()
    return stop


def dead_executors(database_url: str, name: str, executors: Iterable[str]) -> list[str]:
    """The given executor ids whose slot no live process holds (try-lock succeeds; released at once). Our own id
    and ids not of the "<name>-<n>" form are never reported."""
    own = _held.get((database_url, name))
    candidates = sorted({e for e in executors if _slot_of(name, e) is not None and (own is None or e != own[1])})
    if not candidates:
        return []
    dead: list[str] = []
    with psycopg.connect(database_url, autocommit=True) as conn:
        for executor in candidates:
            lock = _lock_name(name, _slot_of(name, executor) or 0)
            row = conn.execute("SELECT pg_try_advisory_lock(hashtext(%s))", (lock,)).fetchone()
            if row and row[0]:
                conn.execute("SELECT pg_advisory_unlock(hashtext(%s))", (lock,))
                dead.append(executor)
    return dead


def executor_alive(database_url: str, name: str, executor: str | None) -> bool:
    """Is a live process other than us holding this executor's slot? Unknown forms count as not alive."""
    if executor is None or _slot_of(name, executor) is None:
        return False
    own = _held.get((database_url, name))
    if own is not None and executor == own[1]:
        return False
    return not dead_executors(database_url, name, [executor])


def dbos_config(database_url: str, *, name: str = "ddra", slots: str | None = None) -> DBOSConfig:
    """`slots`: whose executor slots to use, when not the ones of `name`."""
    return {
        "name": name,
        "system_database_url": database_url,
        "application_version": APPLICATION_VERSION,
        "executor_id": executor_id(database_url, slots or name),
        "log_level": "WARNING",
    }
