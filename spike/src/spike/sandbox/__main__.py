"""CLI: python -m spike.sandbox <task> [<task> ...]

A task passes when both installs succeed, the bumped head FAILS its tests and the human fix PASSES.
"""

import json
import sys

from spike.common.paths import OUT_DIR
from spike.sandbox import task as task_mod
from spike.sandbox import variant


def check(name: str) -> dict[str, object]:
    task = task_mod.load(name)
    print(f"== {name}  {task.image.split('@')[0]}  $ {task.test_cmd}", flush=True)
    head, fixed = variant.run(task, "head"), variant.run(task, "fixed")
    OUT_DIR.mkdir(exist_ok=True)
    record = {"task": name, "image": task.image, "head": head.as_dict(), "fixed": fixed.as_dict()}
    (OUT_DIR / f"sandbox_{name}.json").write_text(json.dumps(record, indent=1))
    passed = head.install_rc == 0 and fixed.install_rc == 0 and head.test_rc != 0 and fixed.test_rc == 0
    row = {"task": name, "verdict": "PASS" if passed else "FAIL"}
    for r in (head, fixed):
        row[f"{r.variant}_install"] = f"rc={r.install_rc} {r.install_s}s"
        row[f"{r.variant}_test"] = f"rc={r.test_rc} {r.test_s}s"
    print(json.dumps(row), flush=True)
    return row


def main(names: list[str]) -> None:
    if not names:
        raise SystemExit(__doc__)
    rows = [check(name) for name in names]
    print(json.dumps(rows, indent=1))


if __name__ == "__main__":
    main(sys.argv[1:])
