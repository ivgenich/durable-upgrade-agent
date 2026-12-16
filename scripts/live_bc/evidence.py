"""`python -m scripts.live_bc.evidence <command> --repo R --pr N [...]`: read-only steps of the live check.

  preflight      no Anthropic key in the environment, and the App has Issues: read
  find-pr        wait for the target Dependabot PR (title has --title-has) and print its number
  approve-line   wait for the App's proposal on the PR and print its `/ddra approve <hash>` line
  wait-ledger    wait until the run's commit ledger row reaches a status (CONFIRMED by default)
  capture        add one labelled snapshot (GitHub + database + request log) to the evidence file
  verdict        decide (b) and (c) from the snapshots and the request log, and write it into the evidence file

Reads GitHub only (as the App, and GET /app with its JWT) and the check's own database. Prints no secret.
"""

import argparse
import json
import os
import re
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from scripts.live_bc import reads
from scripts.live_bc.service import settings

APPROVE = re.compile(r"/ddra approve [0-9a-f]{12,64}")


def _requests(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def _load(out: Path) -> dict[str, Any]:
    return json.loads(out.read_text()) if out.is_file() else {"snapshots": []}


def preflight(args: argparse.Namespace) -> int:
    """Before the run: no Anthropic key in the environment, and the App has Issues: read (check b)."""
    cfg = settings()
    problems: list[str] = []
    if os.environ.get("ANTHROPIC_API_KEY"):
        problems.append("ANTHROPIC_API_KEY is set in the environment: unset it (this check calls no model)")
    perms = reads.app_permissions(cfg)
    if perms.get("issues") != "read":
        problems.append(f"the App has issues={perms.get('issues')!r}; check (b) needs Issues: read")
    print(json.dumps({"app_permissions": perms}, indent=1))
    for p in problems:
        print(f"NOT READY: {p}", file=sys.stderr)
    return 1 if problems else 0


def find_pr(args: argparse.Namespace) -> int:
    """Wait for the open Dependabot PR whose title has `--title-has`; print its number. It must be a same-repo
    update-bot PR with no commit by the App yet."""
    cfg = settings()
    gh = reads.client(cfg, args.repo)
    deadline = time.time() + args.timeout
    while time.time() < deadline:
        for p in gh.get(f"/repos/{args.repo}/pulls", state="open", per_page=100):
            if p["user"]["login"] == "dependabot[bot]" and args.title_has in p["title"]:
                if any(c["author"] == f"{cfg.github_app_slug}[bot]" for c in reads.commits(gh, args.repo, p["number"])):
                    print(f"PR #{p['number']} already carries a commit by the App", file=sys.stderr)
                    return 1
                print(p["number"])
                return 0
        time.sleep(20)
    print(f"no open Dependabot PR with {args.title_has!r} in its title before the timeout", file=sys.stderr)
    return 1


def approve_line(args: argparse.Namespace) -> int:
    cfg = settings()
    gh = reads.client(cfg, args.repo)
    deadline = time.time() + args.timeout
    while time.time() < deadline:
        body = reads.proposal_body(gh, args.repo, args.pr, f"{cfg.github_app_slug}[bot]")
        if body and (found := APPROVE.search(body)):
            print(found.group(0))
            return 0
        time.sleep(15)
    print("no proposal from the App before the timeout", file=sys.stderr)
    return 1


def wait_ledger(args: argparse.Namespace) -> int:
    cfg = settings()
    deadline = time.time() + args.timeout
    while time.time() < deadline:
        rows = [r for r in reads.database(cfg.database_url, args.repo, args.pr)["ledger"] if r["kind"] == "COMMIT"]
        if rows and rows[-1]["status"] == args.status:
            print(json.dumps(rows[-1]))
            return 0
        time.sleep(10)
    print(f"the commit ledger row did not reach {args.status} before the timeout", file=sys.stderr)
    return 1


def capture(args: argparse.Namespace) -> int:
    cfg = settings()
    gh = reads.client(cfg, args.repo)
    pr = reads.pull(gh, args.repo, args.pr)
    snap = {
        "label": args.label,
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
        "app_permissions": reads.app_permissions(cfg),
        "pr": pr,
        "commits": reads.commits(gh, args.repo, args.pr),
        "comments": reads.comments(gh, args.repo, args.pr),
        "checks_on_head": reads.check_conclusions(gh, args.repo, pr["head_sha"]),
        "db": reads.database(cfg.database_url, args.repo, args.pr),
    }
    data = _load(args.out)
    data.update({"pr": f"https://github.com/{args.repo}/pull/{args.pr}", "model": "scripted (MockProvider), $0"})
    data["snapshots"].append(snap)
    args.out.write_text(json.dumps(data, indent=1) + "\n")
    print(f"captured {args.label}")
    return 0


def _writes(requests: list[dict[str, Any]], phase: str) -> int:
    return sum(1 for r in requests if r["phase"] == phase and r["mutation"] == "createCommitOnBranch")


def _activity_reads(requests: list[dict[str, Any]], phase: str) -> int:
    return sum(1 for r in requests if r["phase"] == phase and r["path"].endswith("/activity") and r["method"] == "GET")


def verdict(args: argparse.Namespace) -> int:
    cfg = settings()
    data = _load(args.out)
    last = data["snapshots"][-1]
    requests = _requests(args.request_log)
    bot = f"{cfg.github_app_slug}[bot]"
    webhook_approvals = [
        i
        for i in last["db"]["inbox"]
        if i["event"] == "issue_comment"
        and not i["delivery_id"].startswith("poll:")
        and APPROVE.search(i["comment_first_line"] or "")
    ]
    commit_rows = [r for r in last["db"]["ledger"] if r["kind"] == "COMMIT"]
    app_commits = [c for c in last["commits"] if c["author"] == bot]
    b: dict[str, Any] = {
        "issues_permission": last["app_permissions"].get("issues"),
        "approval_webhook_deliveries": len(webhook_approvals),
        "commit_ledger": commit_rows[-1]["status"] if commit_rows else None,
        "app_commits_on_branch": len(app_commits),
    }
    b["pass"] = (
        b["issues_permission"] == "read"
        and b["approval_webhook_deliveries"] >= 1
        and b["commit_ledger"] == "CONFIRMED"
        and b["app_commits_on_branch"] == 1
    )
    c: dict[str, Any] = {
        "phase1_writes": _writes(requests, "1"),  # killed at publish.before_write: no write may go out
        "phase2_activity_reads": _activity_reads(requests, "2"),  # attempts > 0 and head == expected: log read
        "phase2_writes": _writes(requests, "2"),  # one write, killed before the ledger saw its answer
        "phase3_writes": _writes(requests, "3"),  # the reconcile finds it by trailer: no second write
        "app_commits_on_branch": len(app_commits),
        "commit_ledger": commit_rows[-1]["status"] if commit_rows else None,
        "commit_attempts": commit_rows[-1]["attempts"] if commit_rows else None,
    }
    c["pass"] = (
        c["phase1_writes"] == 0
        and c["phase2_activity_reads"] >= 1
        and c["phase2_writes"] == 1
        and c["phase3_writes"] == 0
        and c["app_commits_on_branch"] == 1
        and c["commit_ledger"] == "CONFIRMED"
    )
    data["verdict"] = {"b_issues_read_approval": b, "c_activity_log_retry": c}
    args.out.write_text(json.dumps(data, indent=1) + "\n")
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
    p.add_argument("--label", default="snapshot")
    p.add_argument("--status", default="CONFIRMED")
    p.add_argument("--timeout", type=float, default=3600)
    args = p.parse_args()
    return COMMANDS[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
