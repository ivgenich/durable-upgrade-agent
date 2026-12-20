"""The live run: one smee forwarder and one webhook filter for the whole run, then each scenario in turn on its
own fresh database. After each scenario the spend goes into the ledger; a red cap stops the run. The evidence is
written after every scenario, so a stop leaves what was done.

Ctrl-C, SIGTERM and SIGHUP (a closed terminal) all end the run the same way: the scenario in progress stops its
service, runs its cleanup, drops its database and is written as INTERRUPTED. A cleanup that fails prints a loud
`NOT CLEANED: ... — manual fix: ...` line. Every error text is scrubbed of secrets before it is written.
"""

import os
import signal
import subprocess
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ddra.bench import provenance
from scripts.live_bc.evidence import status
from scripts.live_e2e import (
    caps,
    env,
    facts,
    hook_filter,
    lane_book,
    leftovers,
    notes12,
    plays,
    preflight,
    procs,
    record,
    verdicts,
)
from scripts.live_e2e.actions import NotRun, Stop
from scripts.live_e2e.hook_filter import Allow
from scripts.live_e2e.lanes import LANES
from scripts.live_e2e.live_actions import LiveActions
from scripts.live_e2e.owner import Gh, second_token_file
from scripts.live_e2e.scenarios import Scenario
from scripts.live_e2e.scrub import scrub
from scripts.live_e2e.toolenv import tool_env

INTERRUPTED = "INTERRUPTED"
# After a scenario: the filter is closed, and the matrix waits this long before the next one, so a late webhook of
# this scenario's close, reopen or cleanup (smee can lag) cannot reach the next scenario's service.
QUIET_S = plays.QUIET_S


@contextmanager
def signals_exit() -> Iterator[None]:
    """SIGTERM and SIGHUP raise SystemExit, as Ctrl-C raises KeyboardInterrupt, so every finally block runs."""

    def stop(signum: int, _frame: object) -> None:
        raise SystemExit(128 + signum)

    old = {sig: signal.signal(sig, stop) for sig in (signal.SIGTERM, signal.SIGHUP)}
    try:
        yield
    finally:
        for sig, handler in old.items():
            signal.signal(sig, handler)


@dataclass
class Paths:
    root: Path
    stamp: str

    @property
    def results(self) -> Path:
        return self.root / "results" / "live"

    @property
    def requests(self) -> Path:
        return self.results / f"e2e-matrix-{self.stamp}.requests.jsonl"

    @property
    def model(self) -> Path:
        return self.results / f"e2e-matrix-{self.stamp}.model.jsonl"

    @property
    def cache(self) -> Path:  # service logs, the forwarder log, the scenario-12 work folder: local only
        return self.root / ".cache" / "live-e2e" / self.stamp


def _local(sc: Scenario, paths: Paths) -> dict[str, Any]:
    work = paths.cache / "s12"
    work.mkdir(parents=True, exist_ok=True)
    verdict = notes12.run(work)
    return {**_entry(sc), "local": True, "verdict": verdict, "record": {}}


def _entry(sc: Scenario) -> dict[str, Any]:
    return {"id": sc.id, "title": sc.title, "expected": sc.expected, "model": sc.model, "cap_usd": sc.cap_usd}


def _github(sc: Scenario, act: LiveActions, paths: Paths) -> None:
    """Run the play; whatever happens (a Stop, a bug, Ctrl-C), stop the service, clean up and drop the database."""
    try:
        try:
            act.begin()
            plays.PLAYS[sc.id](act, sc)
        except NotRun as e:  # the trigger never happened: not a result
            act.record["not_run"] = scrub(str(e))
            status(f"s{sc.id}: NOT RUN: {act.record['not_run']}")
        except Stop as e:
            act.record["stopped"] = scrub(str(e))
            status(f"s{sc.id}: stopped: {act.record['stopped']}")
        except Exception as e:  # recorded and judged
            act.record["error"] = scrub(f"{type(e).__name__}: {e}")[:500]
            status(f"s{sc.id}: error: {act.record['error']}")
        except BaseException as e:  # Ctrl-C, SIGTERM, SIGHUP: clean up below, then end the matrix
            act.record["interrupted"] = type(e).__name__
            status(f"s{sc.id}: interrupted ({type(e).__name__}); cleaning up")
            raise
        if {"stopped", "error", "not_run"} & act.record.keys():
            try:
                act.capture("after the stop")
            except Exception as e:
                act.record["capture_error"] = scrub(f"{type(e).__name__}: {e}")[:300]
    finally:
        _stop_and_clean(sc, act, paths)


def _stop_and_clean(sc: Scenario, act: LiveActions, paths: Paths) -> None:
    notes = act.record.setdefault("not_cleaned", [])
    try:
        act.stop_service()
    except Exception:
        notes.append(leftovers.process("scripts.live_e2e.service", act.svc.proc.pid if act.svc.proc else None))
        leftovers.say(notes[-1])
    act.hooks.allow = Allow()  # nothing reaches a service until the next scenario's begin()
    if cleanup := plays.CLEANUPS.get(sc.id):
        try:
            cleanup(act)
        except Exception as e:
            act.record["cleanup_error"] = scrub(f"{type(e).__name__}: {e}")[:300]
            events = act.record.get("events") or {}
            notes.append(leftovers.cleanup(sc.id, act.lane.repo, int(act.record.get("pr_number") or 0), events))
            leftovers.say(notes[-1])
    act.finish(paths.requests, paths.model)  # drops the database; a failed drop adds its own note
    if not notes:
        act.record.pop("not_cleaned")


def _spend_unknown(rec: dict[str, Any]) -> bool:
    parts = list((rec.get("parts") or {}).values()) or [rec]
    return any("spend_error" in p for p in parts)


def _git(root: Path, *args: str) -> str:
    done = subprocess.run(["git", *args], capture_output=True, text=True, check=False, cwd=root, env=tool_env(git=True))
    return done.stdout.strip()


def code_meta(root: Path) -> dict[str, Any]:
    """Which code ran the matrix: the commit, and the provenance stamp a paid run carries (bench.provenance)."""
    return {
        "code": _git(root, "rev-parse", "HEAD"),
        "code_has_local_changes": provenance.code_version().endswith("-dirty"),  # same rule as the paid-run guard
        "code_version": provenance.code_version(),
        "dirty_diff": provenance.dirty_diff(),
    }


def _spent(rec: dict[str, Any]) -> float:
    parts = list((rec.get("parts") or {}).values()) or [rec]
    return round(sum(facts.spend(p) for p in parts), 6)


def run(selected: list[Scenario], total_usd: float, on_host: str, port: int, paths: Paths) -> int:
    api_key = os.environ.pop("ANTHROPIC_API_KEY", None)  # only real-model services get it, in their own env
    ledger = caps.SpendLedger(total_usd)
    app = env.App.load() if any(s.lane != "local" for s in selected) else env.App.placeholder()
    second, second_why = None, "scenario 6 not selected"
    if any(s.needs_second_account for s in selected):  # only an account with no write access may post (no push)
        login, second_why = preflight.second_account(LANES["py-pytest"].repo)
        token = second_token_file()
        second = Gh(token) if login and token is not None else None  # Gh(None) would post as the owner
    done: list[dict[str, Any]] = []
    meta: dict[str, Any] = {"captured": paths.stamp, "host": on_host, "total_cap_usd": total_usd}
    meta.update(code_meta(paths.root))
    paths.results.mkdir(parents=True, exist_ok=True)
    hooks: hook_filter.FilterServer | None = None
    forwarder: subprocess.Popen[bytes] | None = None
    svc = procs.Service(port, paths.requests, paths.model, paths.cache / "logs")
    book = lane_book.LaneBook()
    with signals_exit():
        try:
            if any(s.lane != "local" for s in selected):
                hooks = hook_filter.start(
                    port + 1, f"http://127.0.0.1:{port}/webhooks/github", paths.cache / "hooks.jsonl"
                )
                smee = app.smee_path.read_text().strip()
                target = f"http://127.0.0.1:{port + 1}/webhooks/github"
                forwarder = procs.start_forwarder(smee, target, env.forwarder_env(), paths.cache / "forwarder.log")
                book.read(lane_book.app_settings(app), {s.lane for s in selected if s.lane != "local"})
                meta["lane_bases"] = {n: vars(b) for n, b in book.bases.items()}
            ran_github = False
            for sc in selected:
                if why := ledger.can_start(sc):
                    done.append({**_entry(sc), "skipped": True, "verdict": verdicts.skipped(why), "record": {}})
                    if ledger.red_reason:
                        break
                    continue
                if sc.lane == "local":
                    entry = _local(sc, paths)
                elif sc.needs_second_account and second is None:
                    entry = {**_entry(sc), "skipped": True, "verdict": verdicts.skipped(second_why), "record": {}}
                elif why_not := book.why_not(sc.lane):
                    entry = {**_entry(sc), "record": {}, "verdict": verdicts.not_run(why_not)}
                else:
                    assert hooks is not None
                    if ran_github:  # a late webhook of the last scenario must not reach this one's service
                        time.sleep(QUIET_S)
                    ran_github = True
                    act = LiveActions(
                        sc,
                        LANES[sc.lane],
                        app,
                        svc,
                        hooks,
                        caps.service_budget(sc, ledger.remaining),
                        paths.cache / "work",
                        paths.stamp,
                        api_key=api_key,
                        on_host=on_host,
                        second=second,
                        base=book.bases.get(sc.lane),
                    )
                    try:
                        _github(sc, act, paths)
                    except BaseException:  # Ctrl-C, SIGTERM, SIGHUP: the scenario cleaned up; write it, then end
                        done.append(_interrupted(sc, act.record, ledger))
                        meta["interrupted"] = sc.id
                        raise
                    if act.record.get("lane_closed") or not act.lane_open():
                        act.record.setdefault("not_cleaned", []).append(book.closed(sc.lane, sc.id))
                    entry = {**_entry(sc), "record": act.record, "verdict": verdicts.verdict(sc, act.record, app.bot)}
                entry.setdefault("skipped", False)
                color = ledger.add(sc, _spent(entry["record"]))
                if _spend_unknown(entry["record"]):
                    ledger.red_reason = ledger.red_reason or f"scenario {sc.id}: the spend could not be read"
                    color = caps.RED
                entry["spent_usd"], entry["cap_color"] = ledger.spent[sc.id], color
                done.append(entry)
                status(f"s{sc.id}: {entry['verdict']['result']}; spent ${ledger.spent[sc.id]:g}; cap {color}")
                meta.update(spent_usd=ledger.total, red=ledger.red_reason)
                record.write(record.document(meta, done, app.bot), paths.results, paths.cache, paths.stamp)
                if color == caps.RED:
                    status(f"red cap: {ledger.red_reason}; stopping the matrix")
                    break
        finally:
            meta["not_cleaned"] = _shut_down(svc, forwarder, hooks) + book.reset_all(Gh())
            meta.update(spent_usd=ledger.total, red=ledger.red_reason)
            out = record.write(record.document(meta, done, app.bot), paths.results, paths.cache, paths.stamp)
            status(f"evidence: {out}")
    failed = [e["id"] for e in done if e["verdict"]["result"] in (verdicts.FAIL, verdicts.NOT_RUN)]
    return 1 if failed or ledger.red_reason else 0


def _interrupted(sc: Scenario, rec: dict[str, Any], ledger: caps.SpendLedger) -> dict[str, Any]:
    try:
        ledger.add(sc, _spent(rec))
    except Exception:  # the record is written either way
        rec["spend_error"] = "not read after the interrupt"
    verdict = {
        "result": INTERRUPTED,
        "checks": {},
        "failed": [],
        "reason": "the run was interrupted (Ctrl-C or a signal)",
    }
    return {**_entry(sc), "skipped": False, "record": rec, "verdict": verdict, "spent_usd": ledger.spent.get(sc.id)}


def _shut_down(
    svc: procs.Service, forwarder: subprocess.Popen[bytes] | None, hooks: hook_filter.FilterServer | None
) -> list[str]:
    notes: list[str] = []
    pid = svc.proc.pid if svc.proc else None
    try:
        svc.stop()
    except Exception:
        notes.append(leftovers.process("scripts.live_e2e.service", pid))
    if forwarder is not None:
        try:
            forwarder.terminate()
            forwarder.wait(timeout=30)
        except Exception:
            notes.append(leftovers.process("smee-client", forwarder.pid))
    if hooks is not None:
        hooks.shutdown()
        hooks.server_close()
    for note in notes:
        leftovers.say(note)
    return notes
