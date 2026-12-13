"""CLI: python -m spike.repair <task> [--model M] [--effort E] [--max-usd N]

1. Build the agent's tree (base + dependency bump, no hidden tests) and install deps in the sandbox.
2. Run the visible tests once to get the failure the agent starts from.
3. Run the agent loop under hard limits.
4. Grade outside the agent: apply DepBench's hidden tests to tree + agent edits and run them offline.
"""

import argparse
import json
import secrets

import anthropic

from spike.common.paths import OUT_DIR, WORK_DIR
from spike.repair import loop
from spike.repair.budget import Budget
from spike.repair.checks import CheckRunner, PatchConflict
from spike.repair.credentials import anthropic_api_key
from spike.repair.prompt import task_message
from spike.repair.workspace import Workspace
from spike.sandbox import task as task_mod
from spike.sandbox import trees
from spike.sandbox.task import Task


def summary_row(name: str) -> dict[str, str]:
    for row in json.loads((task_mod.DEPBENCH_TASKS.parent / "task_summary.json").read_text()):
        if row["folder"] == name:
            return row
    raise KeyError(name)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("task")
    ap.add_argument("--model", default="claude-sonnet-5-5")
    ap.add_argument("--effort", default="medium")
    ap.add_argument("--max-usd", type=float, default=2.0)
    args = ap.parse_args()

    task: Task = task_mod.load(args.task)
    meta = summary_row(args.task)
    run_id = secrets.token_hex(3)
    ws = Workspace(trees.build(task, "agent"))
    checks = CheckRunner(task, ws, run_id)
    budget = Budget(max_usd=args.max_usd, max_llm_calls=25, max_tool_calls=60, worst_case_call_usd=0.40)
    print(f"== {args.task} run={run_id} model={args.model} effort={args.effort} cap=${args.max_usd}", flush=True)
    try:
        checks.install()
        rc0, failure = checks.run_tests()
        print(f"visible tests before repair: rc={rc0}", flush=True)
        client = anthropic.Anthropic(api_key=anthropic_api_key())
        first = task_message(package=meta["library"], old=meta["old_version"], new=meta["new_version"],
                             test_cmd=task.test_cmd, failure=failure)
        result = loop.run(client=client, model=args.model, effort=args.effort, first_message=first,
                          workspace=ws, checks=checks, budget=budget)
        rc_visible, _ = checks.run_tests()
        try:
            rc_hidden, hidden_out = checks.run_tests(hidden_tests=task.test_patch)
        except PatchConflict as exc:
            rc_hidden, hidden_out = -1, f"hidden test patch conflicts with agent edits: {exc}"
    finally:
        checks.cleanup()
    record = {
        "task": args.task, "run_id": run_id, "model": args.model, "effort": args.effort,
        "outcome": result.outcome, "visible_before": rc0, "visible_after": rc_visible,
        "hidden_after": rc_hidden, "hidden_pass": rc_hidden == 0,
        "llm_calls": budget.llm_calls, "tool_calls": budget.tool_calls, "usd": round(budget.spent_usd, 4),
        "edited_files": sorted(ws.edits), "calls": budget.calls,
        "final_text": result.final_text, "tools": result.transcript, "hidden_tail": hidden_out[-1500:],
    }
    OUT_DIR.mkdir(exist_ok=True)
    (OUT_DIR / f"repair_{args.task}_{run_id}.json").write_text(json.dumps(record, indent=1, default=str))
    (WORK_DIR / args.task / f"agent_{run_id}.edits.json").write_text(json.dumps(ws.edits, indent=1))
    keys = ("outcome", "visible_before", "visible_after", "hidden_pass",
            "llm_calls", "tool_calls", "usd", "edited_files")
    print(json.dumps({k: record[k] for k in keys}, indent=1))


if __name__ == "__main__":
    main()
