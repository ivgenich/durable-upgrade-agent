"""CI check: the test shards in .github/workflows/ci.yml together run every test once.

The shards are the `paths` of the `tests` job's matrix. This script collects each shard as CI runs it, collects the
whole suite as a plain `pytest` run does, and compares the test ids. A test no shard runs (such as a new test folder)
or a test two shards run fails the check. A module skipped as a whole at import counts as one id, `SKIPPED path:line`,
so it cannot drop out either.

    uv run python -m scripts.ci_shards

Exit 0: every test is in one shard. Exit 1: some test is not. It collects only: no test runs.
"""

import re
import subprocess  # runs pytest only, with the paths from our own workflow file
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"
_SHARD = re.compile(r"^ +- shard: (?P<name>\S+)\n +paths: (?P<paths>\S.*)$", re.MULTILINE)
_SKIPPED_MODULE = re.compile(r"^SKIPPED \[\d+\] (\S+:\d+): ", re.MULTILINE)
SHOWN = 20


def shards(workflow: str) -> dict[str, list[str]]:
    """Each shard's name and its pytest paths, from the workflow's text."""
    found = {m["name"]: m["paths"].split() for m in _SHARD.finditer(workflow)}
    if not found or len(found) != len(re.findall(r"\bshard: ", workflow)):
        raise ValueError("ci.yml: each `- shard: NAME` must be unique, with `paths: ...` on the next line")
    return found


def ids_in(output: str) -> Counter[str]:
    """The ids in the output of `pytest --collect-only -q`: one per line up to a blank line, then the summary."""
    ids, _, summary = output.partition("\n\n")
    return Counter(ids.splitlines()) + Counter(f"SKIPPED {where}" for where in _SKIPPED_MODULE.findall(summary))


def collect(paths: list[str]) -> Counter[str]:
    argv = [sys.executable, "-m", "pytest", "--collect-only", "-q", *paths]
    done = subprocess.run(argv, cwd=ROOT, capture_output=True, text=True, check=False)  # noqa: S603
    if done.returncode != 0:
        raise RuntimeError(f"pytest could not collect {paths or 'the suite'}:\n{done.stdout[-3000:]}{done.stderr}")
    return ids_in(done.stdout)


def problems(suite: Counter[str], by_shard: dict[str, Counter[str]]) -> list[str]:
    """One line per test id that the shards together do not run as often as the whole suite does."""
    found = []
    for test in sorted(suite.keys() | set().union(*by_shard.values())):
        where = [name for name, ids in by_shard.items() for _ in range(ids[test])]
        if len(where) != suite[test]:
            found.append(f"{test}: {suite[test]} in the suite, {len(where)} in shards ({', '.join(where) or 'none'})")
    return found


def main() -> int:
    suite = collect([])
    by_shard = {name: collect(paths) for name, paths in shards(WORKFLOW.read_text(encoding="utf-8")).items()}
    for name, ids in by_shard.items():
        print(f"{name}: {ids.total()}")
    print(f"whole suite: {suite.total()}")
    wrong = problems(suite, by_shard)
    if wrong:
        print(f"{len(wrong)} test ids are not in one shard. Fix the `paths` in {WORKFLOW.relative_to(ROOT)}:")
        print("\n".join(wrong[:SHOWN]))
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main())
