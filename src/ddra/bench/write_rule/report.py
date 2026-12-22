"""results/write-rule/write-rule.json: what the npm write rule refuses on the 30 real cases ($0, no model, no Docker).

For each case: the files its human fix changes that the rule refuses, which part of the rule refuses each, how much
of the repository's code the configs' references block, and what the model tried to write and was refused in runs A
to C (from their committed records). `what_if` counts the same fixes under rules that follow fewer references. It
changes no rule.

It reads the real cases from the work folder (`ddra-bench cases fetch`) and builds a missing one, with git only. CI
has no cases, so it cannot rebuild this file; a unit test compares its run and table parts with the records and
docs/EVALUATION.md.
"""

import json
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path

from ddra.bench.real.case import RealCase
from ddra.bench.real.manifest import load_manifest
from ddra.bench.real.suite import load_entry
from ddra.bench.write_rule import refs
from ddra.core import path_policy
from ddra.core.paths import work_dir
from ddra.ecosystems.npm import config_refs
from ddra.sandbox.canonical_tree import CanonicalTree

DEFAULT = Path("results/write-rule/write-rule.json")
RUNS = {"A": "real-sonnet-5-5-v030-runA", "B": "real-sonnet-5-5-v030-runB", "C": "real-sonnet-5-5-v030-runC"}
BY_CONFIG = "config_refs"  # a runner config on the base branch reaches the file
BY_PATH = "path_policy"  # the file's own name, type or folder
_NARROW = (refs.BARE_DOT, refs.TYPE_IMPORT, refs.BUILD_ENTRY)
# name -> (kinds of reference not followed, steps from the config)
WHAT_IF: dict[str, tuple[tuple[str, ...], int | None]] = {
    "as_today": ((), None),
    "no_bare_dot": ((refs.BARE_DOT,), None),
    "no_type_imports": ((refs.TYPE_IMPORT,), None),
    "no_build_entry": ((refs.BUILD_ENTRY,), None),
    "none_of_these_three": (_NARROW, None),
    "imports_only": ((*_NARROW, refs.OTHER_STRING), None),
    "two_steps": ((), 2),
    "one_step": ((), 1),
}


def _refused(paths: Iterable[str], tree: CanonicalTree, parent: Mapping[str, str]) -> list[dict[str, object]]:
    out: list[dict[str, object]] = []
    for path in sorted(paths):
        if tree.write_refusal(path) is None:
            continue
        if path in parent:
            out.append({"path": path, "rule": BY_CONFIG, "reached_by": refs.chain(parent, path)[1:]})
        else:
            out.append({"path": path, "rule": BY_PATH, "why": path_policy.write_refusal(path)})
    return out


def _test_loads(case: RealCase, read: config_refs.Reader) -> set[str]:
    """The repo files the hidden tests reach through relative imports (not through aliases or packages)."""
    seen: set[str] = set()
    todo: list[str] = []
    for test in case.hidden_files:
        text = (case.root / "hidden" / test).read_text(encoding="utf-8", errors="replace")
        if config_refs.is_code(test):
            todo += [e.target for e in refs._code_edges(read, test, text)]
    while todo:
        path = todo.pop()
        text_or_none = config_refs._text(read, path) if path not in seen and config_refs.is_code(path) else None
        seen.add(path)
        if text_or_none is not None:
            todo += [e.target for e in refs._code_edges(read, path, text_or_none)]
    return seen


def case_part(case: RealCase) -> tuple[dict[str, object], dict[str, tuple[int, int]]]:
    """The case's row, and per what-if rule (refused source files of the fix, code files the configs block)."""
    tree = CanonicalTree.from_dir(case.repo_dir)
    read: Callable[[str], bytes | None] = tree._base_bytes
    found = refs.graph(read)
    parent = refs.reach(found)
    code = [p for p in tree.list_files() if path_policy.write_refusal(p) is None]
    fix = _refused(case.reference, tree, parent)
    row: dict[str, object] = {
        "fix_files": len(case.reference),
        "fix_refused": fix,
        "fix": "allowed" if not fix else "refused in full" if len(fix) == len(case.reference) else "refused in part",
        "hidden_test_files": len(case.hidden_files),
        "hidden_test_files_refused": _refused(case.hidden_files, tree, parent),
        "code_files": len(code),
        "code_files_blocked_by_configs": sum(p in parent for p in code),
    }
    if fix and case.hidden_files:
        loads = _test_loads(case, read)
        row["hidden_tests_load"] = {
            "files": len(loads),
            "not_refused": sorted(p for p in loads if tree.write_refusal(p) is None),
        }
    counts = {}
    for name, (without, steps) in WHAT_IF.items():
        kept = refs.reach(found, without, steps)
        refused = sum(p in kept or path_policy.write_refusal(p) is not None for p in case.reference)
        counts[name] = (refused, sum(p in kept for p in code))
    return row, counts


def run_part(root: Path) -> dict[str, dict[str, dict[str, object]]]:
    """case id -> run -> its outcome and the paths the model tried to write and was refused."""
    out: dict[str, dict[str, dict[str, object]]] = {}
    for run, folder in RUNS.items():
        for path in sorted((root / "results" / folder).glob("*.json")):
            rec = json.loads(path.read_text(encoding="utf-8"))
            out.setdefault(rec["case_id"], {})[run] = {
                "outcome": rec["outcome"],
                "refused_edits": rec["refused_edits"],
            }
    return out


def build(root: Path) -> str:
    rows: dict[str, dict[str, object]] = {}
    what_if: dict[str, dict[str, object]] = {n: {"fix_refused": {}, "code_files_blocked": 0} for n in WHAT_IF}
    runs = run_part(root)
    for entry in load_manifest(root / "benchmarks" / "real").cases:
        row, counts = case_part(load_entry(entry, root=work_dir("real")))
        rows[entry.task_id] = {"set": entry.set, **row, "runs": runs.get(entry.task_id, {})}
        for name, (refused, blocked) in counts.items():
            part = what_if[name]
            if refused:
                part["fix_refused"][entry.task_id] = refused  # type: ignore[index]
            part["code_files_blocked"] += blocked  # type: ignore[operator]
    data = {
        "schema_version": "1",
        "what": "files the npm write rule refuses on the real cases; paths and counts only",
        "cases": rows,
        "totals": totals(rows),
        "what_if": what_if,
    }
    return json.dumps(data, indent=1, sort_keys=True) + "\n"


def totals(rows: Mapping[str, Mapping[str, object]]) -> dict[str, object]:
    tried = {
        run: sorted(c for c, r in rows.items() if r["runs"].get(run, {}).get("refused_edits"))  # type: ignore[attr-defined]
        for run in RUNS
    }
    return {
        "cases": len(rows),
        "fix_refused": sorted(c for c, r in rows.items() if r["fix_refused"]),
        "hidden_test_file_refused": sorted(c for c, r in rows.items() if r["hidden_test_files_refused"]),
        "configs_block_code": sorted(c for c, r in rows.items() if r["code_files_blocked_by_configs"]),
        "model_refused": tried,
    }


def table(data: Mapping[str, object]) -> str:
    """The table of docs/EVALUATION.md: the cases where the rule refuses part of the human fix."""
    out = [
        "| Case | Fix files refused | Code files the configs block | Refused writes, runs A / B / C |",
        "|---|---|---|---|",
    ]
    for case_id, row in data["cases"].items():  # type: ignore[attr-defined]
        if not row["fix_refused"]:
            continue
        runs = [
            "not run"
            if r not in row["runs"]
            else ", ".join(f"`{p}`" for p in row["runs"][r]["refused_edits"]) or "none"
            for r in RUNS
        ]
        blocked = f"{row['code_files_blocked_by_configs']} of {row['code_files']}"
        out.append(
            f"| `{case_id}` | {len(row['fix_refused'])} of {row['fix_files']} | {blocked} | {' / '.join(runs)} |"
        )
    return "\n".join(out) + "\n"
