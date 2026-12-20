"""`python -m scripts.load.burst --prs 50 --repos 10 --window-s 60 [--sandbox real|stub]`: the burst test.

Starts the fake GitHub and the service (scripts/load/service.py) on a fresh database, seeds the PRs, sends one
signed `opened` delivery per PR spread over the window (plus `--repeats` redeliveries), waits until every PR has its
proposal (or the timeout), samples for `--steady-s` more, then collects and writes
results/load/<date>-burst-<label>.json.
DDRA_LOAD_ADMIN_URL: a Postgres URL with the right to create and drop databases (never printed). $0: the scripted
model, no GitHub writes outside the fake.
"""

import argparse
import json
import os
import secrets
import time
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import psycopg

from ddra.core.config import ACTIVE_RUNS_PER_CHECK
from ddra.sandbox.check_limits import DEFAULT_MAX_INSTALLS
from scripts.load import collect, deliveries, fake, machine, procs, slot_log, summary
from scripts.load.sampler import HARNESS, Sampler

ROOT = Path(__file__).parents[2]
OWNER = "loadtest"


def _args(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="scripts.load.burst", description=__doc__)
    p.add_argument("--prs", type=int, default=50)
    p.add_argument("--repos", type=int, default=10)
    p.add_argument("--window-s", type=float, default=60.0, help="spread the deliveries over this many seconds")
    p.add_argument("--repeats", type=int, default=5, help="send this many deliveries a second time (same id)")
    p.add_argument("--sandbox", choices=["real", "stub"], default="real")
    p.add_argument("--stub-check-s", type=float, default=0.5)
    p.add_argument("--slots", type=int, default=1, help="DDRA_MAX_CONCURRENT_CHECKS")
    p.add_argument("--active-runs", type=int, default=None, help="DDRA_MAX_ACTIVE_RUNS (unset: the service default)")
    p.add_argument("--installs", type=int, default=None, help="DDRA_MAX_CONCURRENT_INSTALLS (unset: the default)")
    p.add_argument("--port", type=int, default=8041)
    p.add_argument("--fake-port", type=int, default=8042)
    p.add_argument("--timeout-s", type=float, default=3600.0)
    p.add_argument("--baseline-s", type=float, default=10.0)
    p.add_argument("--steady-s", type=float, default=60.0)
    p.add_argument("--label", default=None)
    return p.parse_args(argv)


def _done(conn: psycopg.Connection[Any], expected: int) -> bool:
    row = conn.execute(
        "SELECT count(*) FROM repair_runs WHERE state = %s OR terminal", (summary.PROPOSAL_STATE,)
    ).fetchone()
    conn.commit()
    return row is not None and int(row[0]) >= expected


def _wait(url: str, expected: int, timeout_s: float) -> float | None:
    """Epoch seconds when every run had its proposal (or ended), or None at the timeout."""
    deadline = time.monotonic() + timeout_s
    with psycopg.connect(url, application_name=HARNESS) as conn:  # left out of the sampled connection count
        while time.monotonic() < deadline:
            if _done(conn, expected):
                return time.time()
            time.sleep(2)
    return None


def run(a: argparse.Namespace, admin_url: str) -> dict[str, Any]:
    label = a.label or f"{a.prs}pr-{a.sandbox}"
    work = ROOT / ".cache" / "load" / f"{datetime.now(UTC):%Y%m%dT%H%M%SZ}-{label}"
    work.mkdir(parents=True)
    names = fake.repo_names(OWNER, a.repos)
    secret = secrets.token_hex(16)
    fake_url, service_url = f"http://127.0.0.1:{a.fake_port}", f"http://127.0.0.1:{a.port}"
    with procs.fresh_database(admin_url) as (db_url, db_name):
        fake_proc = None
        svc = None
        sampler = None
        exit_code = None
        try:  # everything started here is stopped in the finally, whatever fails
            fake_proc = fake.start(a.fake_port, work / "fake.log")
            fake.create_repos(fake_url, names)
            env = {
                "DDRA_DATABASE_URL": db_url,
                "DDRA_WEBHOOK_SECRET": secret,
                "DDRA_REPOS": ",".join(names),
                "DDRA_WORK_DIR": str(work / "service"),
                "DDRA_MAX_CONCURRENT_CHECKS": str(a.slots),
                "DDRA_LOAD_SLOT_LOG": str(work / "slots.jsonl"),
            }
            if a.active_runs is not None:
                env["DDRA_MAX_ACTIVE_RUNS"] = str(a.active_runs)
            if a.installs is not None:
                env["DDRA_MAX_CONCURRENT_INSTALLS"] = str(a.installs)
            svc = procs.start_service(a.port, fake_url, env, a.sandbox, a.stub_check_s, work / "service.log")
            sampler = Sampler(db_url, db_name, svc.pid, service_url, docker=a.sandbox == "real")
            sampler.start()
            prs = fake.seed(fake_url, OWNER, a.repos, a.prs)
            time.sleep(a.baseline_s)
            burst_start = time.time()
            print(f"burst: {a.prs} PRs over {a.window_s:.0f} s to {a.repos} repos ({a.sandbox} sandbox)", flush=True)
            sent = [asdict(s) for s in deliveries.burst(service_url, secret, prs, a.window_s, a.repeats)]
            drained_at = _wait(db_url, a.prs, a.timeout_s)
            print(f"drained: {'yes' if drained_at else 'NO (timeout)'}; steady sampling {a.steady_s:.0f} s", flush=True)
            time.sleep(a.steady_s)
            sampler.stop()
            with psycopg.connect(db_url, application_name=HARNESS) as conn:
                runs, inbox = collect.per_run(conn), collect.inbox(conn)
                wfs, led = collect.workflows(conn), collect.ledger(conn)
            journal = fake.journal(fake_url)
            pulls = {pr.key: fake.pull(fake_url, pr) for pr in prs}
        finally:
            if sampler is not None:
                sampler.stop()
            if svc is not None:
                exit_code = procs.stop(svc)
            if fake_proc is not None:
                fake_proc.kill()
                fake_proc.wait(10)
    # waiting runs keep a deps volume; the stub uses no Docker
    leftovers = procs.docker_leftovers(OWNER, remove=True) if a.sandbox == "real" else None
    log = collect.log_lines(work / "service.log")
    t = summary.timings(sent, runs, inbox)
    d = summary.drain(sent, runs)
    span = (d["earliest_send"], d["last_proposal"]) if d.get("last_proposal") else None
    commits = sum(1 for w in journal["writes"] if w["kind"] == "commit")
    return {
        "label": label,
        "date": f"{datetime.now(UTC):%Y-%m-%d}",
        "machine": machine.describe(),
        "config": {
            "prs": a.prs,
            "repos": a.repos,
            "window_s": a.window_s,
            "repeats": a.repeats,
            "sandbox": a.sandbox,
            "stub_check_s": a.stub_check_s if a.sandbox == "stub" else None,
            "slots": a.slots,
            "active_runs": a.active_runs or ACTIVE_RUNS_PER_CHECK * a.slots,  # the service's default when unset
            "installs": a.installs or DEFAULT_MAX_INSTALLS,
            "webhook_catch_up_s": 900,
            "wait_poll_s": 900,
        },
        "summary": {
            "drained": drained_at is not None,
            "drain": d,
            "stages": t["stages"],
            "proposals_by": summary.proposals_by(t["per_pr"]),
            "resources": summary.resources(sampler.samples, burst_start, drained_at),
            "api": summary.api_calls(journal["requests"], journal["writes"], span),
            "slots": summary.slot_use(slot_log.read(work / "slots.jsonl"), [r["run_id"] for r in runs], span),
            "end_states": summary.end_states([p.key for p in prs], sent, runs, inbox, pulls, commits),
            "runs_not_as_expected": summary.odd_runs(runs, pulls),
            "workflows": wfs,
            "ledger": led,
            "log": log,
            "service_exit_code": exit_code,
            "docker_leftovers_after_stop": leftovers,
            "sampler_errors": sampler.errors[:20],
        },
        "work_dir": str(work.relative_to(ROOT)),
        "raw": {"sent": sent, "per_pr": t["per_pr"], "runs": runs, "samples": sampler.samples},
    }


def main(argv: list[str] | None = None) -> None:
    a = _args(argv)
    admin_url = os.environ.get("DDRA_LOAD_ADMIN_URL")
    if not admin_url:
        raise SystemExit("set DDRA_LOAD_ADMIN_URL (a Postgres URL that may create and drop databases)")
    result = run(a, admin_url)
    raw = result.pop("raw")  # thousands of ids and samples: kept with the work files, not committed
    (ROOT / result["work_dir"] / "raw.json").write_text(json.dumps(raw, indent=1, default=str) + "\n")
    out = ROOT / "results" / "load" / f"{result['date']}-burst-{result['label']}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=1, default=str) + "\n")
    s = result["summary"]
    print(json.dumps({k: s[k] for k in ("drained", "drain", "resources", "end_states")}, indent=1, default=str))
    print(f"wrote {out.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
