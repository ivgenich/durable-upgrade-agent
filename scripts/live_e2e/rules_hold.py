"""Pass rules of the scenarios that must push nothing: 3 (no canary for unittest), 4 (merge conflict), 5 (new
push mid-run), 6 (approval without write access), 7 (wrong hash), 8 (PR closed). Pure, like rules_push.py."""

from typing import Any

from scripts.live_e2e import facts as f

Checks = dict[str, bool]


def _nothing_pushed(snap: dict[str, Any], requests: list[dict[str, Any]], bot: str, record: f.Record) -> Checks:
    return {
        "no App commit on the branch from this scenario": not f.app_commits(snap, bot, f.start_commits(record)),
        "no commit mutation in the request log": f.commit_mutations(requests) == 0,
        "no commit ledger row": not f.ledger(snap, "COMMIT"),
    }


def unittest_to_person(record: f.Record, bot: str) -> Checks:
    """3: under auto + pristine_canary a `python -m unittest` project still waits for a person. Its outcomes are
    read per test, but the rule has a canary only for pytest (verification/auto_rule.py)."""
    snap = f.last(record)
    run = f.run_id(record)
    route = (f.reached(snap, "AWAITING_APPROVAL", run) or {}).get("policy_route")
    return {
        "run is AWAITING_APPROVAL": f.run_state(snap)[0] == "AWAITING_APPROVAL",
        "policy_route is auto_rule_no_canary_for_runner": route == "auto_rule_no_canary_for_runner",
        "one proposal comment from this run": len(f.proposals(snap, bot, f.instance(record))) == 1,
        "held with no approval": bool(f.event(record, "hold").get("seconds")),
        **_nothing_pushed(snap, record.get("requests") or [], bot, record),
    }


def merge_conflict(record: f.Record, bot: str) -> Checks:
    """4: main changed under the PR after the proposal; the owner approves; the run hands over, pushes nothing."""
    snap = f.last(record)
    return {
        "GitHub showed the PR as dirty before the approval": f.event(record, "conflict").get("mergeable_state")
        == "dirty",
        "owner posted the approve line": bool(f.event(record, "approve").get("comment_id")),
        "run is NEEDS_HUMAN merge_conflict": f.run_state(snap) == ("NEEDS_HUMAN", "merge_conflict"),
        "main was restored": bool(f.event(record, "restore").get("ok")),
        **_nothing_pushed(snap, record.get("requests") or [], bot, record),
    }


def superseded(record: f.Record, bot: str) -> Checks:
    """5: Dependabot force-pushed while the run waited; the old run ends, a run for the new head takes over."""
    snap = f.last(record)
    old_head, new_head = f.event(record, "start").get("head"), f.event(record, "recreate").get("head")
    old_id, new_id = f.run_id(record, "start"), f.run_id(record, "recreate")
    by_id = {r.get("run_id"): r for r in f.runs(snap)}
    old, new = by_id.get(old_id) or {}, by_id.get(new_id) or {}
    # Both runs share the PR; their instance ids tell their proposals apart (the old one is outcome-edited by now).
    old_instance, new_instance = f.instance(record, "start"), f.instance(record, "recreate")
    return {
        "the head moved": bool(old_head) and bool(new_head) and old_head != new_head,
        "old run is SUPERSEDED": old.get("state") == "SUPERSEDED",
        "new run is AWAITING_APPROVAL": new.get("state") == "AWAITING_APPROVAL",
        "one proposal per run": len(f.proposals(snap, bot, old_instance)) == 1
        and len(f.proposals(snap, bot, new_instance)) == 1,
        **_nothing_pushed(snap, record.get("requests") or [], bot, record),
    }


def _ignored(record: f.Record, bot: str, name: str) -> tuple[dict[str, Any], Checks]:
    snap = f.last(record)
    sent = f.event(record, name)
    cid, ts = str(sent.get("comment_id", "")), float(sent.get("ts", 0))
    inbox = [i for i in (snap.get("db") or {}).get("inbox", []) if i.get("comment_id") == cid]
    reads = f.reads_after(record.get("requests") or [], f"/issues/{f.pr_number(record)}/comments", ts)
    return sent, {
        "the comment was posted": bool(cid),
        "its webhook reached the inbox and was processed": any(i.get("processed_at") for i in inbox),
        "the run read the comments after it": bool(reads),
        "run is still AWAITING_APPROVAL": f.run_state(snap)[0] == "AWAITING_APPROVAL",
        "held after the comment": bool(f.event(record, "hold").get("seconds")),
        **_nothing_pushed(snap, record.get("requests") or [], bot, record),
    }


def non_writer(record: f.Record, bot: str) -> Checks:
    """6: a correct approve line from an account without write access does not count."""
    sent, checks = _ignored(record, bot, "second_approve")
    login, ts = str(sent.get("login", "")), float(sent.get("ts", 0))
    looked = f.reads_after(record.get("requests") or [], f"/collaborators/{login}/permission", ts)
    return {**checks, "the run checked that account's permission": bool(login) and bool(looked)}


def wrong_hash(record: f.Record, bot: str) -> Checks:
    """7: an owner's approve line naming another hash does not count."""
    _, checks = _ignored(record, bot, "wrong_approve")
    return checks


def closed(record: f.Record, bot: str) -> Checks:
    """8: the owner closes the PR while the run waits; the run ends and edits its own proposal to say so."""
    snap = f.last(record)
    ts = float(f.event(record, "close").get("ts", 0))
    ours = {int(c["id"]) for c in f.proposals(snap, bot, f.instance(record)) if c.get("id") is not None}
    edits = [r for r in f.comment_edits(record.get("requests") or [], ours) if float(r.get("ts", 0)) > ts]
    return {
        "the PR was closed at capture": (snap.get("pr") or {}).get("state") == "closed",
        "run is CANCELLED pr_closed": f.run_state(snap) == ("CANCELLED", "pr_closed"),
        "this run's proposal was edited after the close": bool(ts) and len(ours) == 1 and bool(edits),
        **_nothing_pushed(snap, record.get("requests") or [], bot, record),
    }
