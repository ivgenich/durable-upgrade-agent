"""Live GitHub evidence (`results/live/*.json`): one line per PR tested, read from what GitHub listed at capture time.

Two shapes exist. A PR record has a top-level `pr` (with its commits, checks, kills and final state, or labelled
`snapshots` whose last one holds them, as scripts/live_bc writes). A case file has `cases`, each with its own `pr`,
and either its own result (`run`, `commits_by_app`) or a top-level `runs` list matched by PR number.
"""

import json
import re
from dataclasses import dataclass
from pathlib import Path

from ddra.bench.site.sources import SiteSourceError, read_object, rel_glob

DONE = "APPROVED_AWAITING_HUMAN_MERGE"
_HUMAN_BOTS = {"dependabot[bot]", "renovate[bot]"}


@dataclass(frozen=True)
class LiveLine:
    file: str
    pr_url: str
    pr_label: str
    tested: str
    result: str
    # Set only on full PR records: the facts the README's Proof line counts.
    final_state: str | None = None
    bot_commits: int | None = None
    merged: bool | None = None
    ci_passed: bool | None = None
    approved_by_hash: bool = False  # the record shows a `/ddra approve <hash>` comment
    kills: int = 0


@dataclass(frozen=True)
class LiveEvidence:
    lines: list[LiveLine]
    not_proven: list[tuple[str, str]]  # (file, text)


def _n(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


def _pr_label(url: str, where: str) -> tuple[str, int]:
    m = re.fullmatch(r"https://github\.com/([^/]+/[^/]+)/pull/(\d+)", url)
    if not m:
        raise SiteSourceError(f"{where}: 'pr' must be a GitHub pull request URL, got {url!r}")
    return f"{m.group(1)}#{m.group(2)}", int(m.group(2))


def _dicts(value: object) -> list[dict[str, object]]:
    return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []


def _bot_commits(commits: list[dict[str, object]]) -> int:
    return sum(1 for c in commits if str(c.get("author", "")).endswith("[bot]") and c.get("author") not in _HUMAN_BOTS)


def _last_snapshot(data: dict[str, object]) -> dict[str, object]:
    snaps = _dicts(data.get("snapshots"))
    return snaps[-1] if snaps else {}


def _final_state(data: dict[str, object]) -> str | None:
    db = _last_snapshot(data).get("db")
    if isinstance(db, dict):
        snap_runs = _dicts(db.get("runs"))
        if snap_runs and isinstance(snap_runs[-1].get("state"), str):
            return str(snap_runs[-1]["state"])
    final = data.get("final_state")
    if isinstance(final, dict) and isinstance(final.get("state"), str):
        return str(final["state"])
    runs = _dicts(data.get("runs"))
    if runs and isinstance(runs[-1].get("state"), str):
        return str(runs[-1]["state"])
    moves = [e.get("data") for e in _dicts(data.get("audit_trail")) if e.get("kind") == "transition"]
    last = moves[-1] if moves else None
    return str(last["to"]) if isinstance(last, dict) and isinstance(last.get("to"), str) else None


def _merged(data: dict[str, object]) -> bool | None:
    final = data.get("final_state")
    for source in (data, final if isinstance(final, dict) else {}):
        if isinstance(source.get("merged"), bool):
            return bool(source["merged"])
    return None


def _kills(data: dict[str, object]) -> tuple[int, str]:
    kills = _dicts(data.get("kills"))
    if kills:
        return len(kills), ", ".join(str(k.get("at", "?")) for k in kills)
    if isinstance(data.get("kill"), str):
        return 1, str(data["kill"]).split(":", 1)[0]
    raw_steps = data.get("steps")
    steps = [s for s in raw_steps if isinstance(s, str) and "SIGKILL" in s] if isinstance(raw_steps, list) else []
    return len(steps), "; ".join(s.split(";", 1)[0] for s in steps)


def _ci(data: dict[str, object]) -> bool | None:
    checks = _dicts(data.get("checks_on_our_commit"))
    if checks:
        return all(c.get("conclusion") == "success" for c in checks)
    return True if isinstance(data.get("ci_on_our_commit"), str) else None


def _pr_record(rel: str, data: dict[str, object]) -> LiveLine:
    url = data.get("pr")
    if not isinstance(url, str):
        raise SiteSourceError(f"{rel}: 'pr' must be a string")
    label, _ = _pr_label(url, rel)
    mode = data.get("mode")
    how = str(mode).split(";", 1)[0] if isinstance(mode, str) else "ddra-live"
    kills, points = _kills(data)
    tested = f"{how}; {kills} SIGKILL{'s' if kills != 1 else ''}" + (f" ({points})" if points else "")
    state = _final_state(data)
    if state is None:
        raise SiteSourceError(f"{rel}: no final state (final_state, runs or audit_trail)")
    bots = _bot_commits(_dicts(data.get("branch_commits_from_github") or _last_snapshot(data).get("commits")))
    merged, ci = _merged(data), _ci(data)
    usage = data.get("usage")
    parts = [state, _n(bots, "bot commit")]
    if ci is not None:
        parts.append("CI passed" if ci else "CI failed")
    if merged is not None:
        parts.append("merged" if merged else "not merged")
    if isinstance(usage, dict) and "calls" in usage and "usd" in usage:
        parts.append(f"{usage['calls']} model calls, ${usage['usd']}")
    approved = "/ddra approve " in json.dumps(data)
    return LiveLine(rel, url, label, tested, "; ".join(parts), state, bots, merged, ci, approved, kills)


def _case_lines(rel: str, data: dict[str, object]) -> list[LiveLine]:
    runs = _dicts(data.get("runs"))
    by_bot = data.get("commits_by_bot") if isinstance(data.get("commits_by_bot"), dict) else {}
    lines = []
    for i, case in enumerate(_dicts(data.get("cases"))):
        url = case.get("pr")
        if not isinstance(url, str):
            raise SiteSourceError(f"{rel}: cases[{i}] needs 'pr'")
        label, number = _pr_label(url, f"{rel} cases[{i}]")
        tested = str(case.get("test") or case.get("case") or "?")
        if isinstance(case.get("action"), str):
            tested += f": {case['action']}"
        if isinstance(case.get("run"), str):
            parts = [str(case["run"])]
            by_app = case.get("commits_by_app")
            if isinstance(by_app, int):
                parts.append(_n(by_app, "bot commit"))
            if case.get("ledger"):
                parts.append(f"ledger {str(case['ledger']).split(' ', 1)[0]}")
        else:
            mine = [f"{r.get('state')} {r.get('reason')}" for r in runs if r.get("pr") == number]
            if not mine:
                raise SiteSourceError(f"{rel}: cases[{i}] has no result ('run', or a 'runs' entry for PR {number})")
            parts = [f"runs on PR {number}: {', '.join(mine)}"]
            if isinstance(by_bot, dict) and isinstance(by_bot.get(str(number)), int):
                parts.append(_n(by_bot[str(number)], "bot commit"))
        lines.append(LiveLine(rel, url, label, tested, "; ".join(parts)))
    if not lines:
        raise SiteSourceError(f"{rel}: 'cases' is empty")
    return lines


def load_live(root: Path) -> LiveEvidence:
    lines: list[LiveLine] = []
    not_proven: list[tuple[str, str]] = []
    for rel in rel_glob(root, "results/live/*.json"):
        data = read_object(root, rel)
        if "pr" in data:
            lines.append(_pr_record(rel, data))
        elif "cases" in data:
            lines.extend(_case_lines(rel, data))
        else:
            raise SiteSourceError(f"{rel}: neither a PR record ('pr') nor a case file ('cases')")
        for key in ("not_proven_live_today", "not_tested_live"):
            items = data.get(key)
            if isinstance(items, list):
                not_proven += [(rel, t) for t in items if isinstance(t, str)]
    if not lines:
        raise SiteSourceError("results/live/: no evidence files")
    return LiveEvidence(lines, not_proven)
