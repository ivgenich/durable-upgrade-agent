"""The matrix's evidence file: results/live/e2e-matrix-<UTC stamp>.json (+ .requests.jsonl and .model.jsonl).

The results page reads every results/live/*.json (ddra.bench.site.live): this file is a case file there, one case
per scenario that reached a PR. A skipped scenario and the local scenario 12 have no PR, so they go to
`not_tested_live` and `local_checks` instead. Until at least one scenario reached a PR the record stays in the
run's .cache folder (an empty `cases` list would break the page build).
"""

import json
from pathlib import Path
from typing import Any

from scripts.live_e2e import facts as f


def case_line(entry: dict[str, Any], bot: str) -> dict[str, Any]:
    """One `cases` entry in the shape site/live.py reads: pr, test, action, run, commits_by_app, ledger."""
    record, verdict = entry["record"], entry.get("verdict") or {}
    parts = record.get("parts") or {}
    final_rec = list(parts.values())[-1] if parts else record
    final = f.last(final_rec)
    state, reason = f.run_state(final)
    scenario_id, title, expected = entry["id"], entry["title"], entry["expected"]
    return {
        "pr": record["pr"],
        "test": f"e2e s{scenario_id}: {title}",
        "action": f"expected {expected}",
        "run": f"{state} {reason or ''}".strip() + f"; {verdict.get('result', 'NOT JUDGED')}",
        "commits_by_app": len(f.app_commits(final, bot, f.start_commits(final_rec))),
        "ledger": f.commit_status(final) or "",
    }


def document(meta: dict[str, Any], scenarios: list[dict[str, Any]], bot: str) -> dict[str, Any]:
    not_run = [s for s in scenarios if s["verdict"].get("result") == "NOT RUN"]
    cases = [case_line(s, bot) for s in scenarios if s["record"].get("pr") and s not in not_run]
    skipped = [f"e2e s{s['id']}: SKIPPED, {s['verdict'].get('reason', '')}" for s in scenarios if s["skipped"]]
    skipped += [f"e2e s{s['id']}: NOT RUN, {s['verdict'].get('reason', '')}" for s in not_run]
    local = [{"scenario": s["id"], **s["verdict"]} for s in scenarios if s.get("local")]
    return {
        **meta,
        "cases": cases,
        "not_tested_live": skipped,
        "local_checks": local,
        "scenarios": scenarios,
    }


def write(doc: dict[str, Any], results: Path, cache: Path, stamp: str) -> Path:
    """results/live/e2e-matrix-<stamp>.json when there is a case; else the .cache copy only. Returns the path."""
    text = json.dumps(doc, indent=1, ensure_ascii=False) + "\n"
    cache.mkdir(parents=True, exist_ok=True)
    (cache / "matrix.json").write_text(text)
    if not doc["cases"]:
        return cache / "matrix.json"
    out = results / f"e2e-matrix-{stamp}.json"
    out.write_text(text)
    return out
