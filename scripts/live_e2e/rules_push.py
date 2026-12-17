"""Pass rules of the scenarios that push a commit: 1, 2 (approved, CI green), 9 (CI red), 10 (kills), 11 (auto).

Each rule returns named checks (name -> bool) from the record alone (facts.py). A scenario passes when every
check holds; verdicts.py adds the model and spend checks every scenario shares.
"""

from typing import Any

from scripts.live_e2e import facts as f

Checks = dict[str, bool]


def _pushed_once(snap: dict[str, Any], requests: list[dict[str, Any]], bot: str, record: f.Record) -> Checks:
    ours = f.app_commits(snap, bot, f.start_commits(record))
    rows = f.ledger(snap, "COMMIT")
    return {
        "one App commit on the branch from this scenario": len(ours) == 1,
        "that commit is this run's ledger result": bool(rows) and ours == [rows[-1].get("result_sha")],
        "one commit mutation in the request log": f.commit_mutations(requests) == 1,
        "commit ledger CONFIRMED": f.commit_status(snap) == "CONFIRMED",
    }


def _green_on_our_commit(snap: dict[str, Any]) -> bool:
    rows = f.ledger(snap, "COMMIT")
    ours = rows[-1].get("result_sha") if rows else None
    checks = snap.get("checks_on_head", [])
    head = (snap.get("pr") or {}).get("head_sha")
    return bool(checks) and head == ours and all(c.get("conclusion") == "success" for c in checks)


def approved_and_green(record: f.Record, bot: str) -> Checks:
    """1 and 2: the owner approved the patch hash; one commit; CI green on it; the run waits for a review."""
    snap = f.last(record)
    state, _ = f.run_state(snap)
    return {
        "owner posted the approve line": bool(f.event(record, "approve").get("comment_id")),
        **_pushed_once(snap, record.get("requests") or [], bot, record),
        "every check on our commit is success": _green_on_our_commit(snap),
        "run is AWAITING_REVIEW": state == "AWAITING_REVIEW",
    }


def ci_red(record: f.Record, bot: str) -> Checks:
    """9: the push lands, the CI lint fails, the run reports it and pushes nothing more."""
    snap = f.last(record)
    state, reason = f.run_state(snap)
    ended = f.reached(snap, "NEEDS_HUMAN") or {}
    failing = [str(x) for x in ended.get("failing") or []]
    return {
        **_pushed_once(snap, record.get("requests") or [], bot, record),
        "run is NEEDS_HUMAN ci_failed": (state, reason) == ("NEEDS_HUMAN", "ci_failed"),
        "the failing checks name lint": any("lint" in name for name in failing),
        "held after the ending with no new commit": bool(f.event(record, "hold").get("seconds")),
    }


def killed_twice(record: f.Record, bot: str) -> Checks:
    """10: killed after the proposal post, then after the commit write; restarted each time."""
    snap = f.last(record)
    requests = record.get("requests") or []
    state, _ = f.run_state(snap)
    pr = f.pr_number(record)
    return {
        "phase 1 stopped at its failpoint (137)": f.event(record, "kill1").get("exit") == 137,
        "phase 2 stopped at its failpoint (137)": f.event(record, "kill2").get("exit") == 137,
        "one proposal comment from this run": len(f.proposals(snap, bot, f.instance(record))) == 1,
        "one comment post in the request log": len(f.comment_posts(requests, pr)) == 1,
        **_pushed_once(snap, requests, bot, record),
        "the commit was written in phase 2": f.commit_mutations(requests, "10:2") == 1,
        "no commit mutation in phase 3": f.commit_mutations(requests, "10:3") == 0,
        "run is AWAITING_REVIEW": state == "AWAITING_REVIEW",
    }


def auto_rule(record: f.Record, bot: str) -> Checks:
    """11: part b (patch edits a test file) goes to a person; part a (safe patch) is pushed with no approval."""
    parts = record.get("parts") or {}
    b, a = parts.get("b") or {}, parts.get("a") or {}
    snap_b, snap_a = f.last(b), f.last(a)
    run_a = f.run_id(a)
    route_b = (f.reached(snap_b, "AWAITING_APPROVAL") or {}).get("policy_route")
    return {
        "b: run is AWAITING_APPROVAL": f.run_state(snap_b)[0] == "AWAITING_APPROVAL",
        "b: policy_route is auto_rule_patch_edits_tests": route_b == "auto_rule_patch_edits_tests",
        "b: no App commit": not f.app_commits(snap_b, bot, f.start_commits(b)),
        "b: no commit mutation": f.commit_mutations(b.get("requests") or []) == 0,
        "a: no approve line was posted": not f.event(a, "approve"),
        "a: no proposal from its run": f.instance(a) is not None and not f.proposals(snap_a, bot, f.instance(a)),
        "a: never AWAITING_APPROVAL": run_a is not None and f.reached(snap_a, "AWAITING_APPROVAL", run_a) is None,
        "a: reached PUBLISHING": run_a is not None and f.reached(snap_a, "PUBLISHING", run_a) is not None,
        **{f"a: {k}": v for k, v in _pushed_once(snap_a, a.get("requests") or [], bot, a).items()},
    }
