"""`report`: the shadow suite's counts from the ledger alone, kept apart from every other suite (never pooled).

  discovered      case records (each registered before any repair)
  repaired        repair records whose case installed; with a patch; accepted (PATCH_PROPOSED: every gate passed)
  could not       repair records whose sandbox install failed (NOT_REPAIRABLE: install failed, and the older
    install       "ERROR: RuntimeError: <case>: install failed: ..." rows): counted apart from repaired cases
  host blocked    repair records whose lockfile needs a host the sandbox proxy blocks (NOT_REPAIRABLE: lockfile
                  host blocked, found at build before the install): counted apart too
  labels          correct, incorrect, not_gradeable (with reasons), pending (repaired, no grade yet),
                  could_not_install and lockfile_host_blocked (never graded, out of every rate), not repaired
  gradeable n     correct + incorrect; correct k / n with a 95% Wilson interval (bench.stats)
  false accepts   accepted and incorrect, over accepted gradeable cases (docs/EVALUATION.md's metric), with its interval
  cost            what the repairs booked against the caps: model calls priced, or the case cap where a failure's
                  spend was unknown (every old ERROR row books the case cap; the ledger is never rewritten)

Writes results/shadow/summary.json and summary.md; `--check` fails when the committed pair is stale.
"""

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

from ddra.bench.stats import wilson
from ddra.shadow import ledger as shadow_ledger

SUMMARY = Path("results/shadow/summary")
ACCEPTED = "PATCH_PROPOSED"
LABELS = (
    "correct",
    "incorrect",
    "not_gradeable",
    "pending",
    "could_not_install",
    "lockfile_host_blocked",
    "not_repaired",
)


def install_failed(repair: dict[str, Any]) -> bool:
    return shadow_ledger.install_failed(str(repair.get("end_state") or ""))


def host_blocked(repair: dict[str, Any]) -> bool:
    return shadow_ledger.host_blocked(str(repair.get("end_state") or ""))


def never_ran(repair: dict[str, Any]) -> bool:
    return shadow_ledger.never_ran(str(repair.get("end_state") or ""))


def _interval(k: int, n: int) -> dict[str, Any]:
    low, high = wilson(k, n)
    return {"k": k, "n": n, "rate": round(k / n, 4) if n else None, "wilson95": [round(low, 4), round(high, 4)]}


def reason_key(reason: str) -> str:
    """A reason without its numbers and detail, so like reasons count together."""
    head = re.split(r"[:;(]", reason, maxsplit=1)[0].strip()
    return re.sub(r"#\d+", "#N", head)


def summarize(records: list[dict[str, Any]]) -> dict[str, Any]:
    cases = shadow_ledger.by_kind(records, "case")
    repairs = shadow_ledger.by_kind(records, "repair")
    grades = shadow_ledger.by_kind(records, "grade")
    labels: Counter[str] = Counter()
    reasons: Counter[str] = Counter()
    for cid in cases:
        if cid in repairs and install_failed(repairs[cid]):
            labels["could_not_install"] += 1  # never graded (grade.ungraded); a grade line, if any, is not counted
        elif cid in repairs and host_blocked(repairs[cid]):
            labels["lockfile_host_blocked"] += 1  # never graded either
        elif cid in grades:
            labels[str(grades[cid].get("outcome"))] += 1
            if grades[cid].get("outcome") == "not_gradeable":
                reasons[reason_key(str(grades[cid].get("reason") or ""))] += 1
        elif cid in repairs:
            labels["pending"] += 1
        else:
            labels["not_repaired"] += 1
    gradeable = [cid for cid in cases if grades.get(cid, {}).get("outcome") in ("correct", "incorrect")
                 and not (cid in repairs and never_ran(repairs[cid]))]  # fmt: skip
    correct = sum(grades[cid]["outcome"] == "correct" for cid in gradeable)
    accepted = [cid for cid in gradeable if repairs[cid].get("end_state") == ACCEPTED]
    false_accepts = sum(grades[cid]["outcome"] == "incorrect" for cid in accepted)
    cost = round(sum(float(r.get("cost_usd") or 0.0) for cid, r in repairs.items() if cid in cases), 4)
    return {
        "suite": "shadow",
        "note": "Shadow cases only, never pooled with the synthetic, real or hold-out suites.",
        "discovered": len(cases),
        "repaired": sum(cid in repairs and not never_ran(repairs[cid]) for cid in cases),
        "could_not_install": sum(cid in repairs and install_failed(repairs[cid]) for cid in cases),
        "lockfile_host_blocked": sum(cid in repairs and host_blocked(repairs[cid]) for cid in cases),
        "repaired_with_patch": sum(bool(repairs[cid].get("patch_path")) for cid in cases if cid in repairs),
        "accepted": sum(repairs[cid].get("end_state") == ACCEPTED for cid in cases if cid in repairs),
        "labels": {k: labels.get(k, 0) for k in LABELS},
        "not_gradeable_reasons": dict(sorted(reasons.items(), key=lambda kv: (-kv[1], kv[0]))),
        "correct": _interval(correct, len(gradeable)),
        "false_accepts": _interval(false_accepts, len(accepted)),
        "cost_usd": cost,
        "cost_per_correct_usd": round(cost / correct, 4) if correct else None,
    }


def _ci(i: dict[str, Any]) -> str:
    low, high = i["wilson95"]
    return f"{i['k']} of {i['n']} (95% interval {low:.2f} to {high:.2f})" if i["n"] else "0 of 0 (nothing graded yet)"


def markdown(s: dict[str, Any]) -> str:
    lab = s["labels"]
    rows = [
        ("Discovered (registered before repair)", str(s["discovered"])),
        ("Repaired / with a patch / accepted by the gates",
         f"{s['repaired']} / {s['repaired_with_patch']} / {s['accepted']}"),
        ("Could not install in the sandbox (no model call)", str(s["could_not_install"])),
        ("Lockfile needs a host the sandbox blocks (no model call)", str(s["lockfile_host_blocked"])),
        ("Correct / incorrect / not gradeable / pending / could not install / host blocked / not repaired",
         " / ".join(str(lab[k]) for k in LABELS)),
        ("Correct among gradeable", _ci(s["correct"])),
        ("Wrong among accepted (false accepts)", _ci(s["false_accepts"])),
        ("Cost booked against the caps", f"${s['cost_usd']:.4f}"),
    ]  # fmt: skip
    out = ["# Shadow mode summary", "", s["note"], "", "| What | Count |", "|---|---|"]
    out += [f"| {what} | {value} |" for what, value in rows]
    if s["not_gradeable_reasons"]:
        out += ["", "| Not gradeable because | Cases |", "|---|---|"]
        out += [f"| {r} | {n} |" for r, n in s["not_gradeable_reasons"].items()]
    return "\n".join(out) + "\n"


def render(root: Path) -> tuple[str, str]:
    s = summarize(shadow_ledger.read_dicts(root / shadow_ledger.LEDGER))
    return json.dumps(s, indent=1, sort_keys=True) + "\n", markdown(s)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="shadow report", description="Shadow-mode summary from the ledger.")
    p.add_argument("--root", type=Path, default=Path(), help="repository root (holds results/shadow/)")
    p.add_argument("--check", action="store_true", help="fail if the committed summary files are stale")
    args = p.parse_args(argv)
    paths = (args.root / SUMMARY.with_suffix(".json"), args.root / SUMMARY.with_suffix(".md"))
    texts = render(args.root)
    if args.check:
        stale = [str(p) for p, t in zip(paths, texts, strict=True) if not p.is_file() or p.read_text("utf-8") != t]
        if stale:
            print(f"stale shadow summary: {stale}; run the report without --check", file=sys.stderr)
            return 1
        return 0
    for path, text in zip(paths, texts, strict=True):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    print(texts[1], end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
