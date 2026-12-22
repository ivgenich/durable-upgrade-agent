"""`python -m scripts.live_bc.evidence <command> --repo R --pr N [...]`: read-only steps of the live check.

  preflight      no Anthropic key in the environment, and the App's installation on R has Issues: read
                 (--record saves the result into the evidence file)
  find-pr        wait for the target Dependabot PR (title has --title-has) and print its number
  approve-line   wait for the App's proposal on the PR and print its `/ddra approve <hash>` line
  wait-ledger    wait until the run's commit ledger row reaches a status (CONFIRMED by default)
  capture        add one labelled snapshot (GitHub + database + request and model logs) to the evidence file
  verdict        decide (b) and (c) from the snapshots and the request log, and write it into the evidence file

Reads GitHub only (as the App, and GET /app and /repos/R/installation with its JWT) and the check's own database.
Prints no secret. Status lines go to stderr with a UTC timestamp; a command's answer goes to stdout.
"""

import argparse
import json
import os
import re
import sys
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ddra.github.errors import RateLimitedError, UnclearResponseError
from scripts.live_bc import reads
from scripts.live_bc.reqlog import logged
from scripts.live_bc.service import settings

APPROVE = re.compile(r"/ddra approve [0-9a-f]{12,64}")


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def status(message: str) -> None:
    """One status line on stderr, with a UTC timestamp, so a slow wait can be traced."""
    print(f"{_now()} {message}", file=sys.stderr, flush=True)


def poll[T](step: Callable[[], T | None], *, timeout: float, interval: float, waiting: str) -> T | None:
    """Call `step` until it returns a value or `timeout` passes. An unclear GitHub answer or a rate limit is
    reported and retried, not fatal (these steps only read)."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        pause = interval
        try:
            found = step()
        except UnclearResponseError as e:
            status(f"unclear GitHub answer ({e}); retrying")
        except RateLimitedError as e:
            status(f"{e}; retrying")
            pause = max(interval, e.retry_after_s)
        else:
            if found is not None:
                return found
            status(waiting)
        time.sleep(pause)
    return None


def _requests(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def _load(out: Path) -> dict[str, Any]:
    return json.loads(out.read_text()) if out.is_file() else {"snapshots": []}


def _save(out: Path, data: dict[str, Any]) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, indent=1) + "\n")


def preflight(args: argparse.Namespace) -> int:
    """Before the run: no Anthropic key in the environment, and the App's installation has Issues: read (check b)."""
    cfg = settings()
    problems: list[str] = []
    if os.environ.get("ANTHROPIC_API_KEY"):
        problems.append("ANTHROPIC_API_KEY is set in the environment: unset it (this check calls no model)")
    installed = reads.installation_permissions(cfg, args.repo)
    if installed.get("issues") != "read":
        problems.append(f"the installation on {args.repo} has issues={installed.get('issues')!r}; (b) needs read")
    record = {
        "at": _now(),
        "app_permissions": reads.app_permissions(cfg),
        "installation_permissions": installed,
        "problems": problems,
    }
    print(json.dumps(record, indent=1))
    if args.record:
        data = _load(args.out)
        data["preflight"] = record
        _save(args.out, data)
    for p in problems:
        print(f"NOT READY: {p}", file=sys.stderr)
    return 1 if problems else 0


def find_pr(args: argparse.Namespace) -> int:
    """Wait for the open Dependabot PR whose title has `--title-has`; print its number. It must be a same-repo
    update-bot PR with no commit by the App yet."""
    cfg = settings()
    gh = reads.client(cfg, args.repo)
    bot = f"{cfg.github_app_slug}[bot]"

    def step() -> tuple[int, bool] | None:
        for p in gh.get(f"/repos/{args.repo}/pulls", state="open", per_page=100):
            if p["user"]["login"] == "dependabot[bot]" and args.title_has in p["title"]:
                touched = any(c["author"] == bot for c in reads.commits(gh, args.repo, p["number"]))
                return p["number"], touched
        return None

    found = poll(step, timeout=args.timeout, interval=20, waiting="no target Dependabot PR yet")
    if found is None:
        status(f"no open Dependabot PR with {args.title_has!r} in its title before the timeout")
        return 1
    number, touched = found
    if touched:
        status(f"PR #{number} already carries a commit by the App")
        return 1
    print(number)
    return 0


def approve_line(args: argparse.Namespace) -> int:
    """Wait for the App's proposal on the PR; print its approve line. These GETs go to the request log too."""
    cfg = settings()
    gh = logged(reads.clients(cfg), args.request_log, phase="approve-line")(args.repo)

    def step() -> str | None:
        body = reads.proposal_body(gh, args.repo, args.pr, f"{cfg.github_app_slug}[bot]")
        found = APPROVE.search(body) if body else None
        return found.group(0) if found else None

    line = poll(step, timeout=args.timeout, interval=15, waiting=f"no proposal from the App on #{args.pr} yet")
    if line is None:
        status("no proposal from the App before the timeout")
        return 1
    print(line)
    return 0


def wait_ledger(args: argparse.Namespace) -> int:
    cfg = settings()

    def step() -> dict[str, Any] | None:
        rows = [r for r in reads.database(cfg.database_url, args.repo, args.pr)["ledger"] if r["kind"] == "COMMIT"]
        return rows[-1] if rows and rows[-1]["status"] == args.status else None

    row = poll(step, timeout=args.timeout, interval=10, waiting=f"commit ledger row not {args.status} yet")
    if row is None:
        status(f"the commit ledger row did not reach {args.status} before the timeout")
        return 1
    print(json.dumps(row))
    return 0


def model_calls(path: Path) -> dict[str, Any]:
    """What the service's model log shows: the provider classes the runtime called, and how many calls."""
    lines = _requests(path)
    by_phase: dict[str, int] = {}
    for line in lines:
        by_phase[line["phase"]] = by_phase.get(line["phase"], 0) + 1
    return {
        "provider_classes": sorted({line["provider"] for line in lines}),
        "calls": len(lines),
        "calls_by_phase": by_phase,
        "source": "model log written by scripts/live_bc/service.py (LoggedProvider)",
    }


def capture(args: argparse.Namespace) -> int:
    cfg = settings()
    gh = reads.client(cfg, args.repo)
    pr = reads.pull(gh, args.repo, args.pr)
    snap = {
        "label": args.label,
        "at": _now(),
        "app_permissions": reads.app_permissions(cfg),
        "installation_permissions": reads.installation_permissions(cfg, args.repo),
        "pr": pr,
        "commits": reads.commits(gh, args.repo, args.pr),
        "comments": reads.comments(gh, args.repo, args.pr),
        "checks_on_head": reads.check_conclusions(gh, args.repo, pr["head_sha"], cfg.github_app_id),
        "db": reads.database(cfg.database_url, args.repo, args.pr),
    }
    data = _load(args.out)
    data.update({"pr": f"https://github.com/{args.repo}/pull/{args.pr}", "model": model_calls(args.model_log)})
    data["snapshots"].append(snap)
    _save(args.out, data)
    status(f"captured {args.label}")
    return 0


def _when(text: str) -> datetime:
    """GitHub's `2026-12-16T20:28:34Z` and Postgres' `2026-12-16 20:28:38.348952+00:00` alike."""
    return datetime.fromisoformat(text)


def _writes(requests: list[dict[str, Any]], phase: str) -> list[dict[str, Any]]:
    return [r for r in requests if r["phase"] == phase and r["mutation"] == "createCommitOnBranch"]


def _activity_reads(requests: list[dict[str, Any]], phase: str) -> list[dict[str, Any]]:
    return [r for r in requests if r["phase"] == phase and r["path"].endswith("/activity") and r["method"] == "GET"]


def issues_at(data: dict[str, Any], when: datetime) -> dict[str, str | None]:
    """The installation's issues permission in the last record (preflight or snapshot) before `when` and in the
    one after it: the two readings that bracket the approval."""
    records = ([data["preflight"]] if "preflight" in data else []) + data["snapshots"]
    readings = sorted(
        (_when(r["at"]), (r.get("installation_permissions") or {}).get("issues")) for r in records if "at" in r
    )
    before = [issues for at, issues in readings if at <= when]
    after = [issues for at, issues in readings if at > when]
    return {"before": before[-1] if before else None, "after": after[0] if after else None}


def check_b(data: dict[str, Any], bot: str) -> dict[str, Any]:
    """(b): the approval comment reached the service by webhook, before any catch-up poll copy of it and before
    the run moved on, while the installation had Issues: read; and the run pushed one commit, CONFIRMED."""
    last = data["snapshots"][-1]
    approvals = [c for c in last["comments"] if c["user"] != bot and APPROVE.search(c["first_line"] or "")]
    approval = approvals[-1] if approvals else None
    copies = [i for i in last["db"]["inbox"] if approval and i["comment_id"] == str(approval["id"])]
    hooks = sorted(_when(i["received_at"]) for i in copies if not i["delivery_id"].startswith("poll:"))
    polls = sorted(_when(i["received_at"]) for i in copies if i["delivery_id"].startswith("poll:"))
    posted = _when(approval["created_at"]) if approval else None
    moves = sorted(_when(a["at"]) for a in last["db"]["audit"] if a["kind"] == "transition")
    moved = next((m for m in moves if posted and m > posted), None)
    hook = hooks[0] if hooks else None
    commit_rows = [r for r in last["db"]["ledger"] if r["kind"] == "COMMIT"]
    b: dict[str, Any] = {
        "approval_comment_id": approval["id"] if approval else None,
        "installation_issues_at_approval": issues_at(data, posted) if posted else {"before": None, "after": None},
        "approval_webhook_deliveries": len(hooks),
        "approval_webhook_received_at": hook.isoformat() if hook else None,
        "approval_poll_copy_received_at": polls[0].isoformat() if polls else None,
        "run_state_change_after_approval_at": moved.isoformat() if moved else None,
        "commit_ledger": commit_rows[-1]["status"] if commit_rows else None,
        "app_commits_on_branch": sum(1 for c in last["commits"] if c["author"] == bot),
    }
    b["webhook_before_poll_copy"] = hook is not None and all(hook < p for p in polls)
    b["webhook_before_state_change"] = hook is not None and moved is not None and hook < moved
    b["pass"] = (
        b["installation_issues_at_approval"] == {"before": "read", "after": "read"}
        and b["webhook_before_poll_copy"]
        and b["webhook_before_state_change"]
        and b["commit_ledger"] == "CONFIRMED"
        and b["app_commits_on_branch"] == 1
    )
    return b


def check_c(data: dict[str, Any], requests: list[dict[str, Any]], bot: str) -> dict[str, Any]:
    """(c): no write in phase 1; in phase 2 the activity log is read before the one write; none in phase 3."""
    last = data["snapshots"][-1]
    commit_rows = [r for r in last["db"]["ledger"] if r["kind"] == "COMMIT"]
    reads2, writes2 = _activity_reads(requests, "2"), _writes(requests, "2")
    c: dict[str, Any] = {
        "phase1_writes": len(_writes(requests, "1")),  # killed at publish.before_write: no write may go out
        "phase2_activity_reads": len(reads2),  # attempts > 0 and head == expected: log read
        "phase2_writes": len(writes2),  # one write, killed before the ledger saw its answer
        "phase2_activity_read_before_write": bool(reads2 and writes2) and reads2[0]["ts"] < writes2[0]["ts"],
        "phase3_writes": len(_writes(requests, "3")),  # the reconcile finds it by trailer: no second write
        "app_commits_on_branch": sum(1 for c in last["commits"] if c["author"] == bot),
        "commit_ledger": commit_rows[-1]["status"] if commit_rows else None,
        "commit_attempts": commit_rows[-1]["attempts"] if commit_rows else None,
    }
    c["pass"] = (
        c["phase1_writes"] == 0
        and c["phase2_activity_reads"] >= 1
        and c["phase2_writes"] == 1
        and c["phase2_activity_read_before_write"]
        and c["phase3_writes"] == 0
        and c["app_commits_on_branch"] == 1
        and c["commit_ledger"] == "CONFIRMED"
    )
    return c


def verdict(args: argparse.Namespace) -> int:
    cfg = settings()
    data = _load(args.out)
    bot = f"{cfg.github_app_slug}[bot]"
    b = check_b(data, bot)
    c = check_c(data, _requests(args.request_log), bot)
    data["verdict"] = {"b_issues_read_approval": b, "c_activity_log_retry": c}
    _save(args.out, data)
    print(json.dumps(data["verdict"], indent=1))
    return 0 if b["pass"] and c["pass"] else 1


COMMANDS = {
    "preflight": preflight,
    "find-pr": find_pr,
    "approve-line": approve_line,
    "wait-ledger": wait_ledger,
    "capture": capture,
    "verdict": verdict,
}


def main() -> int:
    p = argparse.ArgumentParser(prog="live_bc.evidence", description=__doc__)
    p.add_argument("command", choices=sorted(COMMANDS))
    p.add_argument("--repo", required=True)
    p.add_argument("--pr", type=int, default=0)
    p.add_argument("--title-has", default="Bump click from 7.1.2")
    p.add_argument("--out", type=Path, default=Path("results/live/live-checks-bc.json"))
    p.add_argument("--request-log", type=Path, default=Path("results/live/live-checks-bc.requests.jsonl"))
    p.add_argument("--model-log", type=Path, default=Path("results/live/live-checks-bc.model.jsonl"))
    p.add_argument("--record", action="store_true", help="preflight: save the result into the evidence file")
    p.add_argument("--label", default="snapshot")
    p.add_argument("--status", default="CONFIRMED")
    p.add_argument("--timeout", type=float, default=3600)
    args = p.parse_args()
    return COMMANDS[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
