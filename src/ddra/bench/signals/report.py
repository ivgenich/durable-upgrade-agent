"""Turn coverage rows, changelogs and stored patches into per-patch signal rows and per-group flag counts.

Flag rules (fixed in code before the full coverage run; a two-case trial ran first):
  coverage   any_uncovered: at least one changed source line the visible tests did not execute
             half_uncovered: under half of the measurable changed source lines executed
  notes      breaking_untouched: the changelog names breaking API names for the range and the patch touches none
             all_untouched: the same with every code-span name in the range
  agreement  disagree: the case's mean pairwise Jaccard over runs 2 to 4 is under 0.5 (model patches only)
A patch the signal cannot measure is counted apart ("not measurable", with the reason), never as unflagged.
"""

import json
from collections import Counter, defaultdict
from pathlib import Path

from ddra.bench.real.case import RealCase
from ddra.bench.signals import agreement, release_notes
from ddra.bench.signals.patches import NOW_BLOCKED, PAID_MAIN, Patch
from ddra.bench.stats import wilson

FLAGS = {
    "coverage": ("any_uncovered", "half_uncovered"),
    "notes": ("breaking_untouched", "all_untouched"),
    "agreement": ("disagree",),
}


def group(p: Patch) -> str:
    if p.kind == "human":
        return "human_accepted" if p.accepted_recorded else "human_rejected"
    paid = p.dataset in PAID_MAIN
    if p.case_id in NOW_BLOCKED and p.accepted_recorded and p.label == "incorrect" and paid:
        return "react_element"
    if p.accepted_today:
        prefix = "still_wrong" if p.label == "incorrect" else "correct_accepted"
        return prefix if paid else f"{prefix}_older"
    return "model_rejected" if paid else "model_rejected_older"


def coverage_signal(row: dict[str, object] | None, recorded_rc: int | None) -> dict[str, object]:
    if row is None:
        return {"status": "not measured: no body kept (hashes only)"}
    if "not_applicable" in row:
        return {"status": f"not measurable: {row['not_applicable']}"}
    if "error" in row:
        return {"status": "not measured: sandbox error", "error": str(row["error"])[:120]}
    changed = row.get("changed") or {}
    assert isinstance(changed, dict)
    if not changed:
        return {"status": "no source change"}
    if row.get("visible_rc") not in (0, None) and recorded_rc == 0:
        return {"status": "not measurable: visible tests failed under coverage but passed when recorded",
                "visible_rc": row.get("visible_rc")}  # fmt: skip
    probe = row.get("probe")
    assert isinstance(probe, dict)
    files: dict[str, object] = {}
    cov = unc = unk = 0
    for path in changed:
        got = probe.get(path, {})
        c, u, k = (list(got.get(x, [])) for x in ("covered", "uncovered", "unknown"))
        js = path.endswith((".js", ".mjs", ".cjs"))
        if got.get("via") == "v8" and not got.get("loaded") and (row.get("runner") != "node-v8" or not js):
            c, u, k = [], [], c + u + k  # not in the runner's report, or transpiled: V8 alone cannot tell
        cov, unc, unk = cov + len(c), unc + len(u), unk + len(k)
        files[path] = {"via": got.get("via"), "loaded": got.get("loaded"), "changed": changed[path],
                       "covered": c, "uncovered": u, "unknown": k}  # fmt: skip
    measurable = cov + unc
    out: dict[str, object] = {
        "status": "measured" if measurable else "not measurable: no changed line maps to executable code",
        "runner": row.get("runner"),
        "changed_lines": cov + unc + unk,
        "covered": cov,
        "uncovered": unc,
        "unknown": unk,
        "fraction": round(cov / measurable, 3) if measurable else None,
        "visible_rc": row.get("visible_rc"),
        "recorded_visible_rc": recorded_rc,
        "files": files,
    }
    if measurable:
        out["any_uncovered"] = unc > 0
        out["half_uncovered"] = cov / measurable < 0.5
    return out


def notes_signal(p: Patch, notes_dir: Path) -> dict[str, object]:
    if p.repo_dir is None:
        return {"status": "not measured: no body kept (hashes only)"}
    path = notes_dir / f"{p.case_id}.txt"
    if not p.old_version or not path.is_file():
        return {"status": "no notes available", "notes": "no notes available"}
    try:
        notes = release_notes.load_notes(path, p.old_version, p.new_version)
    except ValueError:
        return {"status": "no notes available", "notes": "versions not comparable"}
    out = release_notes.match(notes, release_notes.touched_identifiers(p.base, p.patched))
    if out["notes"] != "found":
        return {"status": "no notes available", **out}
    status: dict[str, object] = {"status": "measured", **out}
    b, a = out["breaking_names"], out["all_names"]
    assert isinstance(b, int)
    assert isinstance(a, int)
    if b:
        status["breaking_untouched"] = not out["matched_breaking"]
    if a:
        status["all_untouched"] = not out["matched_all"]
    if not b and not a:
        status["status"] = "not measurable: no code-span names in the range"
    return status


def agreement_by_case(patches: list[Patch]) -> dict[str, dict[str, object]]:
    by_case: dict[str, list[Patch]] = defaultdict(list)
    for p in patches:
        if p.kind == "model" and p.dataset in PAID_MAIN:
            by_case[p.case_id].append(p)
    out: dict[str, dict[str, object]] = {}
    for case_id, group_ in sorted(by_case.items()):
        bodies = [p for p in group_ if p.repo_dir is not None]
        if len(bodies) == len(group_):
            ag = agreement.case_agreement(
                [agreement.change_set(p.base, p.patched) for p in bodies],
                [frozenset(p.patched) for p in bodies],
            )
            via = "patch bodies"
        else:
            ag = agreement.hash_agreement([_digests(p) for p in group_])
            via = "file hashes only"
        row: dict[str, object] = {"runs": ag.runs, "pairs": ag.pairs, "mean": _r(ag.mean), "min": _r(ag.minimum),
                                  "same_files": ag.same_files, "via": via}  # fmt: skip
        row["status"] = (
            "measured"
            if ag.mean is not None
            else "not measurable: hash-only patches differ"
            if ag.pairs
            else "not measurable: only one run made a patch"
        )
        if ag.mean is not None:
            row["disagree"] = ag.mean < 0.5
        out[case_id] = row
    return out


def _digests(p: Patch) -> dict[str, str]:
    return dict(p.hashes)


def _r(x: float | None) -> float | None:
    return None if x is None else round(x, 3)


def _tally(rows: list[dict[str, object]], signal: str, flag: str) -> dict[str, object]:
    measured = [r for r in rows if flag in r[signal]]  # type: ignore[operator]
    flagged = [r for r in measured if r[signal][flag]]  # type: ignore[index]
    lo, hi = wilson(len(flagged), len(measured))
    reasons = Counter(str(r[signal]["status"]) for r in rows if flag not in r[signal])  # type: ignore[index, operator]
    return {
        "patches": len(rows),
        "measured": len(measured),
        "flagged": len(flagged),
        "wilson95": [round(lo, 2), round(hi, 2)],
        "cases_flagged": sorted({str(r["case_id"]) for r in flagged}),
        "cases_measured": len({r["case_id"] for r in measured}),
        "not_measured": dict(sorted(reasons.items())),
    }


def write(
    patches: list[Patch],
    rows: dict[str, dict[str, object]],
    real: dict[str, RealCase],
    notes_dir: Path,
    out_dir: Path,
) -> dict[str, object]:
    agree = agreement_by_case(patches)
    per_patch: list[dict[str, object]] = []
    for p in patches:
        key = f"{p.dataset}/{p.file}"
        per_patch.append({
            "dataset": p.dataset, "case_id": p.case_id, "file": p.file, "kind": p.kind, "label": p.label,
            "accepted_recorded": p.accepted_recorded, "accepted_today": p.accepted_today, "group": group(p),
            "coverage": coverage_signal(rows.get(key), p.visible_after_rc),
            "notes": notes_signal(p, notes_dir),
            "agreement": agree.get(p.case_id, {"status": "not applicable: not a model patch of runs 2 to 4"})
            if p.kind == "model" and p.dataset in PAID_MAIN
            else {"status": "not applicable: not a model patch of runs 2 to 4"},
        })  # fmt: skip
    groups = sorted({str(r["group"]) for r in per_patch})
    tables: dict[str, object] = {}
    for signal, flags in FLAGS.items():
        for flag in flags:
            tables[f"{signal}.{flag}"] = {
                g: _tally([r for r in per_patch if r["group"] == g], signal, flag) for g in groups
            }
    summary: dict[str, object] = {
        "schema_version": "1",
        "about": "Candidate risk signals measured at $0 on stored patches. In-sample: the flag rules were chosen "
        "knowing which patches are wrong; no hold-out. See README.md.",
        "flag_rules": __doc__,
        "groups": {g: sum(1 for r in per_patch if r["group"] == g) for g in groups},
        "tables": tables,
        "agreement_by_case": agree,
        "notes_by_case": _notes_cases(patches, notes_dir, real),
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "signals.json").write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    with (out_dir / "patches.jsonl").open("w", encoding="utf-8") as f:
        for r in per_patch:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    return summary


def _notes_cases(patches: list[Patch], notes_dir: Path, real: dict[str, RealCase]) -> dict[str, object]:
    out: dict[str, object] = {}
    for p in patches:
        if p.case_id in out or not p.old_version:
            continue
        path = notes_dir / f"{p.case_id}.txt"
        if not path.is_file():
            out[p.case_id] = {"package": p.package, "notes": "no changelog in the installed package"}
            continue
        n = release_notes.load_notes(path, p.old_version, p.new_version)
        out[p.case_id] = {"package": p.package, "range": f"{p.old_version} -> {p.new_version}",
                          "entries_in_range": n.sections, "breaking_names": sorted(n.breaking),
                          "all_names": len(n.all)}  # fmt: skip
    return out
