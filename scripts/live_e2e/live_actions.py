"""The live implementation of actions.Actions: real processes, real GitHub writes as the owner, real waits.

One object per scenario. It owns the scenario's databases (one per part; scenario 11 has two) and its record:
events with UTC and epoch times, snapshots, and the spend read from each database just before it is dropped.
"""

import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ddra.core.config import Settings
from scripts.live_bc.evidence import poll, status
from scripts.live_e2e import cited, dbreads, env, lanes, leftovers, procs, snapshot, waits
from scripts.live_e2e.actions import NotRun, Stop
from scripts.live_e2e.hook_filter import Allow, FilterServer
from scripts.live_e2e.owner import Gh
from scripts.live_e2e.scenarios import Scenario
from scripts.live_e2e.scrub import scrub


def _jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


@dataclass
class LiveActions:
    scenario: Scenario
    lane: lanes.Lane
    app: env.App
    svc: procs.Service
    hooks: FilterServer
    budget_usd: float
    work_dir: Path
    stamp: str
    api_key: str | None = None
    on_host: str = "mac"
    owner: Gh = field(default_factory=Gh)
    second: Gh | None = None
    record: dict[str, Any] = field(default_factory=dict)
    _rec: dict[str, Any] = field(default_factory=dict)
    _db: str = ""
    _url: str = ""
    _pr: int = 0
    _run: str = ""
    _instance: str = ""  # the run row's instance id: it tells this scenario's proposal from earlier ones (ours.py)
    _saved_main: str | None = None

    def __post_init__(self) -> None:
        self.record.update(events={}, snapshots=[])
        self._rec = self.record
        self.hooks.allow = Allow()  # nothing passes until begin() checked the repo

    # --- databases and parts ---

    def begin(self) -> None:
        refused = lanes.repo_refusal(self.lane.repo)
        if refused:
            raise NotRun(refused)
        self.hooks.allow = Allow(repo=self.lane.repo, branch_has=self.lane.branch_has, prs=set())
        self._new_db("main")

    def _new_db(self, part: str) -> None:
        self._db = f"ddra_e2e_{self.stamp.lower()}_{self.scenario.id}_{part}"
        self._url = procs.create_db(self._db)
        status(f"s{self.scenario.id}: database {self._db} created")

    def _close_db(self) -> None:
        if not self._db:
            return
        try:
            self._rec["spend_final"] = dbreads.spend(self._url)
        except Exception as e:  # recorded; the matrix treats the spend as unknown and stops after this scenario
            self._rec["spend_error"] = scrub(f"{type(e).__name__}: {e}")[:300]
            status(f"s{self.scenario.id}: could not read the spend: {self._rec['spend_error']}")
        name, self._db, self._url = self._db, "", ""
        try:
            procs.drop_db(name)
            status(f"s{self.scenario.id}: database {name} dropped")
        except Exception:
            note = leftovers.database(name)
            self.record.setdefault("not_cleaned", []).append(note)
            leftovers.say(note)

    def part(self, name: str) -> None:
        self.stop_service()
        self._close_db()
        self.record.setdefault("parts", {})[name] = {"events": {}, "snapshots": [], "pr_number": self._pr}
        self._rec = self.record["parts"][name]
        self._run = self._instance = ""
        self._new_db(name)

    def finish(self, request_log: Path, model_log: Path) -> None:
        """Stop the service, read the spend, drop the database; attach this scenario's log lines."""
        self.stop_service()
        self._close_db()
        requests, calls = _jsonl(request_log), _jsonl(model_log)
        targets = [(self.record, f"{self.scenario.id}:")]
        targets += [(p, f"{self.scenario.id}:{n}") for n, p in (self.record.get("parts") or {}).items()]
        for rec, prefix in targets:
            rec["requests"] = [r for r in requests if str(r.get("phase", "")).startswith(prefix)]
            rec["model_calls"] = [c for c in calls if str(c.get("phase", "")).startswith(prefix)]

    @property
    def cfg(self) -> Settings:
        return Settings(  # type: ignore[call-arg]  # pydantic-settings' init option
            _env_file=None,
            database_url=self._url,
            github_app_id=int(self.app.app_id),
            github_private_key_path=self.app.key_path,
            github_app_slug=self.app.slug,
        )

    def _event(self, name: str, **data: Any) -> None:
        stamp = {"at": datetime.now(UTC).isoformat(timespec="seconds"), "ts": round(time.time(), 3)}
        self._rec["events"][name] = {**stamp, **data}

    # --- the service ---

    def service(self, model: str, phase: str, failpoint: str = "") -> None:
        environ = env.service_env(
            self.app,
            self.scenario,
            database_url=self._url,
            budget_usd=self.budget_usd,
            work_dir=self.work_dir,
            phase=phase,
            failpoint=failpoint,
            api_key=self.api_key,
            on_host=self.on_host,
        )
        if procs.listening(self.svc.port):  # it would answer the up-check below in our service's place
            raise Stop(f"port {self.svc.port} is in use by another process before the service started")
        pid = self.svc.start(model, environ, phase)
        fp = f", failpoint {failpoint}" if failpoint else ""
        status(f"s{self.scenario.id}: service pid {pid}, model {model}, phase {phase}{fp}")

        def up() -> bool | None:
            if not self.svc.alive():
                raise Stop(f"the service (pid {pid}) exited before it listened; see its log in .cache/live-e2e")
            return True if procs.listening(self.svc.port) else None

        if poll(up, timeout=180, interval=2, waiting="service not listening yet") is None:
            raise Stop("the service did not start listening within 180 s")
        if not self.svc.alive():  # the port was free before; the listener must be our child, still running
            raise Stop(f"the service (pid {pid}) exited right after it listened")

    def expect_kill(self, event: str, timeout: float) -> None:
        rc = self.svc.wait_exit(timeout=timeout)
        self._event(event, exit=rc)
        if rc is None:
            self.svc.stop()
            raise Stop(f"the service did not stop at its failpoint within {timeout:g} s; it was stopped")
        if rc != procs.KILLED:
            raise Stop(f"expected the failpoint's SIGKILL (137), got {rc}")

    def stop_service(self) -> None:
        self.svc.stop()

    # --- the lane's PR and its run ---

    def find_pr(self) -> int:
        found = waits.find_pr(self.cfg, self.lane.repo, self.lane.title_has, timeout=7200)
        if found is None:
            raise NotRun(f"no open Dependabot PR with {self.lane.title_has!r} on {self.lane.repo}")
        refused = cited.refusal(self.lane.repo, found)
        if refused:
            raise NotRun(refused)
        self._pr = found
        self.hooks.allow.prs.add(found)
        self.record.update(pr_number=found, pr=f"https://github.com/{self.lane.repo}/pull/{found}")
        self._rec["pr_number"] = found
        return found

    def retrigger(self, event: str) -> str:
        """Close the lane's PR and reopen it at once, as the owner: the `reopened` webhook starts the run.

        Closing a Dependabot PR makes Dependabot comment that it will ignore that version; reopening is expected to
        resume it, but that is not verified here. If the reopen fails (Dependabot deleted its branch, say), the PR
        stays closed: a loud NOT CLEANED line names the fix, and the scenario is NOT RUN.
        """
        if waits.runs_now(self._url, self.lane.repo, self._pr):
            raise NotRun("a run existed before the trigger (a stray webhook); the scenario did not start cleanly")
        head = waits.head(self.cfg, self.lane.repo, self._pr)
        self.owner.set_state(self.lane.repo, self._pr, "closed")
        closed_ts = round(time.time(), 3)
        try:
            self.owner.set_state(self.lane.repo, self._pr, "open")
        except Exception as e:
            note = leftovers.closed_pr(self.lane.repo, self._pr)
            self.record.setdefault("not_cleaned", []).append(note)
            leftovers.say(note)
            raise NotRun(f"the PR was closed but could not be reopened: {scrub(str(e))[:200]}") from e
        state = waits.pr_state(self.cfg, self.lane.repo, self._pr, "open", timeout=120)
        now = waits.head(self.cfg, self.lane.repo, self._pr)
        self._event(event, head=now, old_head=head, closed_ts=closed_ts, state=state)
        if state != "open":
            note = leftovers.closed_pr(self.lane.repo, self._pr)
            self.record.setdefault("not_cleaned", []).append(note)
            leftovers.say(note)
            raise NotRun("GitHub did not show the PR open again within 120 s after the reopen")
        return now

    def recreate(self, event: str) -> str:
        old = waits.head(self.cfg, self.lane.repo, self._pr)
        posted = self.owner.comment(self.lane.repo, self._pr, "@dependabot recreate")
        new = waits.fresh_head(self.cfg, self.lane.repo, self._pr, old, timeout=1800)
        self._event(event, old_head=old, head=new, comment_id=posted["comment_id"])
        if new is None:
            raise NotRun("Dependabot did not act on `@dependabot recreate` within 30 minutes")
        return new

    def wait_run(self, event: str) -> str:
        sha = str(self._rec["events"][event]["head"])
        run = waits.run_for_head(self._url, self.lane.repo, self._pr, sha, timeout=900)
        if run is None:
            raise NotRun(f"no run started for {sha[:12]} within 15 minutes of the trigger")
        self._run = str(run["run_id"])
        self._instance = dbreads.instance(self._url, self._run) or ""
        self._rec["events"][event].update(run_id=self._run, instance_id=self._instance)
        return self._run

    def wait_state(self, *wanted: str, timeout: float = 3600) -> str:
        state = waits.run_state(self._url, self._run, frozenset(wanted), timeout)
        if state not in wanted:
            raise Stop(f"the run is {state} (wanted {' or '.join(wanted)})")
        return state

    def wait_ledger(self, status_wanted: str) -> None:
        if waits.ledger_status(self._url, self._run, status_wanted, timeout=1800) is None:
            raise Stop(f"the commit ledger row did not reach {status_wanted}")

    # --- comments and PR state ---

    def _approve_line(self) -> str:
        line = waits.approve_line(self.cfg, self.lane.repo, self._pr, self.app.bot, self._instance, timeout=1800)
        if line is None:
            raise Stop("no proposal from the App for this run")
        return line

    def approve(self, event: str = "approve", line: Callable[[str], str] | None = None) -> None:
        text = self._approve_line()
        text = line(text) if line else text
        self._event(event, line=text, **self.owner.comment(self.lane.repo, self._pr, text))

    def second_approve(self, event: str) -> None:
        if self.second is None:
            raise Stop("no second account")
        text = self._approve_line()
        self._event(event, line=text, **self.second.comment(self.lane.repo, self._pr, text))

    def comment(self, body: str, event: str) -> None:
        self._event(event, body=body, **self.owner.comment(self.lane.repo, self._pr, body))

    def wait_seen(self, event: str) -> None:
        sent = self._rec["events"][event]
        if waits.comment_seen(self._url, str(sent["comment_id"]), timeout=600) is None:
            raise Stop(f"the {event} comment never reached the service")
        path = f"/issues/{self._pr}/comments"

        def read_after() -> bool | None:
            lines = _jsonl(self.svc.request_log)
            hit = any(
                r.get("method") == "GET" and str(r.get("path", "")).endswith(path) and float(r["ts"]) > sent["ts"]
                for r in lines
            )
            return True if hit else None

        if poll(read_after, timeout=600, interval=10, waiting="the run has not read the comments yet") is None:
            raise Stop("the run did not read the comments after the comment")

    def wait_outcome_edit(self, event: str) -> None:
        """Wait until the request log shows the PATCH of this run's own proposal comment, after `event`."""
        cid = waits.proposal_id(self.cfg, self.lane.repo, self._pr, self.app.bot, self._instance, timeout=300)
        if cid is None:
            raise Stop("no single proposal comment from this run")
        after = float(self._rec["events"][event]["ts"])
        end = f"/issues/comments/{cid}"

        def patched() -> float | None:
            for r in _jsonl(self.svc.request_log):
                if r.get("method") == "PATCH" and str(r.get("path", "")).endswith(end) and float(r["ts"]) > after:
                    return float(r["ts"])
            return None

        ts = poll(patched, timeout=600, interval=10, waiting=f"no PATCH of comment {cid} in the request log yet")
        self._event("outcome_edit", proposal_comment_id=cid, patch_ts=ts)
        if ts is None:
            raise Stop(f"the run did not edit its proposal comment {cid} within 600 s")

    def set_pr_state(self, state: str, event: str) -> None:
        self.owner.set_state(self.lane.repo, self._pr, state)
        self._event(event, state=state)

    def conflict_main(self, event: str) -> None:
        text, sha = self.owner.get_file(self.lane.repo, lanes.CONFLICT_PATH)
        self._saved_main = text
        message = f"e2e matrix: conflict for scenario {self.scenario.id}"
        commit = self.owner.put_file(self.lane.repo, lanes.CONFLICT_PATH, lanes.conflicting(text), sha, message)
        self._event(event, commit=commit)

    def restore_main(self, event: str) -> None:
        if self._saved_main is None:
            self._event(event, ok=True, note="nothing was changed on main")
            return
        now, sha = self.owner.get_file(self.lane.repo, lanes.CONFLICT_PATH)
        commit = None
        if now != self._saved_main:
            message = f"e2e matrix: restore after scenario {self.scenario.id}"
            commit = self.owner.put_file(self.lane.repo, lanes.CONFLICT_PATH, self._saved_main, sha, message)
        self._event(event, ok=True, commit=commit)

    def wait_mergeable(self, wanted: str, event: str) -> None:
        found = waits.mergeable_state(self.cfg, self.lane.repo, self._pr, wanted, timeout=600)
        self._event(event, mergeable_state=found)
        if found != wanted:
            raise Stop(f"GitHub did not show the PR as {wanted}")

    # --- watching and capturing ---

    def hold(self, seconds: float) -> None:
        status(f"s{self.scenario.id}: holding {seconds:g} s")
        time.sleep(seconds)
        self._event("hold", seconds=seconds)

    def capture(self, label: str) -> None:
        self._rec["snapshots"].append(snapshot.capture(self.cfg, self.lane.repo, self._pr, label))
        status(f"s{self.scenario.id}: captured {label}")
