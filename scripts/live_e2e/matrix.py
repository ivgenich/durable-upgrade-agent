"""The live run: one smee forwarder and one webhook filter for the whole run, then each scenario in turn on its
own fresh database. After each scenario the spend goes into the ledger; a red cap stops the run. The evidence is
written after every scenario, so a stop leaves what was done."""

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from scripts.live_bc.evidence import status
from scripts.live_e2e import caps, env, facts, hook_filter, notes12, plays, preflight, procs, record, verdicts
from scripts.live_e2e.actions import Stop
from scripts.live_e2e.lanes import LANES
from scripts.live_e2e.live_actions import LiveActions
from scripts.live_e2e.owner import Gh, second_token_file
from scripts.live_e2e.scenarios import Scenario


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
        except Stop as e:
            act.record["stopped"] = str(e)
            status(f"s{sc.id}: stopped: {e}")
        except Exception as e:  # recorded and judged
            act.record["error"] = f"{type(e).__name__}: {e}"[:500]
            status(f"s{sc.id}: error: {act.record['error']}")
        if "stopped" in act.record or "error" in act.record:
            try:
                act.capture("after the stop")
            except Exception as e:
                act.record["capture_error"] = type(e).__name__
    finally:
        act.stop_service()
        if cleanup := plays.CLEANUPS.get(sc.id):
            try:
                cleanup(act)
            except Exception as e:
                act.record["cleanup_error"] = f"{type(e).__name__}: {e}"[:300]
        act.finish(paths.requests, paths.model)


def _git(root: Path, *args: str) -> str:
    return subprocess.run(["git", *args], capture_output=True, text=True, check=False, cwd=root).stdout.strip()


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
    meta["code"] = _git(paths.root, "rev-parse", "HEAD")
    meta["code_has_local_changes"] = bool(_git(paths.root, "status", "--porcelain", "--untracked-files=no"))
    paths.results.mkdir(parents=True, exist_ok=True)
    hooks = forwarder = None
    svc = procs.Service(port, paths.requests, paths.model, paths.cache / "logs")
    try:
        if any(s.lane != "local" for s in selected):
            hooks = hook_filter.start(port + 1, f"http://127.0.0.1:{port}/webhooks/github", paths.cache / "hooks.jsonl")
            smee = app.smee_path.read_text().strip()
            target = f"http://127.0.0.1:{port + 1}/webhooks/github"
            forwarder = procs.start_forwarder(smee, target, env.forwarder_env(), paths.cache / "forwarder.log")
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
            else:
                assert hooks is not None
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
                )
                _github(sc, act, paths)
                entry = {**_entry(sc), "record": act.record, "verdict": verdicts.verdict(sc, act.record, app.bot)}
            entry.setdefault("skipped", False)
            color = ledger.add(sc, _spent(entry["record"]))
            entry["spent_usd"], entry["cap_color"] = ledger.spent[sc.id], color
            done.append(entry)
            status(f"s{sc.id}: {entry['verdict']['result']}; spent ${ledger.spent[sc.id]:g}; cap {color}")
            meta.update(spent_usd=ledger.total, red=ledger.red_reason)
            record.write(record.document(meta, done, app.bot), paths.results, paths.cache, paths.stamp)
            if color == caps.RED:
                status(f"red cap: {ledger.red_reason}; stopping the matrix")
                break
    finally:
        svc.stop()
        if forwarder is not None:
            forwarder.terminate()
        if hooks is not None:
            hooks.shutdown()
    meta.update(spent_usd=ledger.total, red=ledger.red_reason)
    out = record.write(record.document(meta, done, app.bot), paths.results, paths.cache, paths.stamp)
    status(f"evidence: {out}")
    failed = [e["id"] for e in done if e["verdict"]["result"] == verdicts.FAIL]
    return 1 if failed or ledger.red_reason else 0
