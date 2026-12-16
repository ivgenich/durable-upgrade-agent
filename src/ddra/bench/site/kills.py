"""Kill-matrix summaries (`results/kill-matrix-*.summary.json`, from `python -m tests.faults.summary`).

Timing is optional: a summary may carry `recovery_latency` and `end_to_end`, each an object with a median, a p95
and n, at the top level or (as `tests/faults/summary.py` writes them) under `recovery.overall`. A key may name its
unit (`median_s`, `p95_ms`) or the object may hold `unit`. Absent, the page says "not measured yet".

Kills and controls: a test whose parameters hold `None` kills nothing (a control run). `tests/faults/summary.py`
records `kill_runs`, `control_runs`, `kill_write_runs` (killed runs that can write to GitHub), the workflow
`application_version` and the `commit`. A summary written before those fields existed gets kills and controls
from its JUnit file, and the rest from LEGACY, written by hand with its source named.
"""

import json
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

from ddra.bench.site.sources import SiteSourceError, need_int, read_object, read_text, rel_glob

# Hook for summaries that predate the recorded fields. Re-running the kill matrix with today's tests/faults/summary.py
# writes these fields into the new summary, and an entry here is then never read for it.
# Empty since the ddra-9 re-run, whose summary records every field. An entry names a summary file and the fields
# written by hand for it, each with a comment saying where the value came from.
LEGACY: dict[str, dict[str, object]] = {}

TIMING_FIELDS = ("recovery_latency", "end_to_end")
_UNITS = {"s": "s", "ms": "ms", "seconds": "s", "milliseconds": "ms"}


@dataclass(frozen=True)
class Timing:
    median: float
    p95: float
    n: int
    unit: str


@dataclass(frozen=True)
class KillSummary:
    file: str
    junit_file: str | None
    cases: int
    repeats: int
    tests: int
    passed: int
    failed: int
    duplicate_writes: int
    github_write_tests: int | None
    timings: dict[str, Timing | None]
    kill_runs: int | None = None
    control_runs: int | None = None
    kill_write_runs: int | None = None
    kill_points: int | None = None
    application_version: str | None = None
    commit: str | None = None
    by_hand: tuple[str, ...] = ()  # fields taken from LEGACY, not from a result file
    # Kill runs whose test failed: a failure is not counted as an observed kill (one may end before its kill point).
    failed_kill_runs: int = 0
    failed_kill_write_runs: int = 0  # of them, runs in the writes log (they can write to GitHub)


def junit_controls(text: str, rel: str) -> tuple[int, int]:
    """(kill runs, control runs) in a JUnit file: a control's parameters hold `None`."""
    try:
        root = ET.fromstring(text)  # noqa: S314 - our own committed file
    except ET.ParseError as exc:
        raise SiteSourceError(f"{rel}: not valid XML ({exc})") from exc
    kills = controls = 0
    for tc in root.iter("testcase"):
        m = re.search(r"\[(.*)\]$", tc.get("name", ""))
        if m and "None" in m.group(1).split("-"):
            controls += 1
        else:
            kills += 1
    return kills, controls


def _opt_int(data: dict[str, object], key: str) -> int | None:
    value = data.get(key)
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _opt_str(data: dict[str, object], key: str) -> str | None:
    value = data.get(key)
    return value if isinstance(value, str) and value else None


def _kill_points(data: dict[str, object]) -> int | None:
    recovery = data.get("recovery")
    points = recovery.get("kill_points") if isinstance(recovery, dict) else None
    return len(points) if isinstance(points, dict) and points else None


def _stat(raw: dict[str, object], stem: str, where: str) -> tuple[float, str]:
    for key, value in raw.items():
        if key == stem or key.startswith(f"{stem}_"):
            if not isinstance(value, int | float) or isinstance(value, bool):
                raise SiteSourceError(f"{where}.{key}: must be a number")
            suffix = key.removeprefix(stem).removeprefix("_")
            return float(value), _UNITS.get(suffix, "")
    raise SiteSourceError(f"{where}: needs '{stem}'")


def _timing(raw: object, where: str) -> Timing | None:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise SiteSourceError(f"{where}: must be an object with median, p95 and n")
    median, unit = _stat(raw, "median", where)
    p95, unit95 = _stat(raw, "p95", where)
    n = need_int(raw, "n", where)
    named = raw.get("unit")
    unit = _UNITS.get(named, named) if isinstance(named, str) else (unit or unit95 or "s")
    return Timing(median, p95, n, unit)


def _timings(data: dict[str, object], rel: str) -> dict[str, Timing | None]:
    recovery = data.get("recovery")
    overall = recovery.get("overall") if isinstance(recovery, dict) else None
    out: dict[str, Timing | None] = {}
    for f in TIMING_FIELDS:
        if f in data:
            out[f] = _timing(data[f], f"{rel} {f}")
        elif isinstance(overall, dict):
            out[f] = _timing(overall.get(f), f"{rel} recovery.overall.{f}")
        else:
            out[f] = None
    return out


def _test_id(name: str) -> str:
    """tests/faults/test_x.py::t[p] (writes log) and tests.faults.test_x::t[p] (summary) -> one form."""
    module, _, test = name.partition("::")
    return module.removesuffix(".py").replace("/", ".") + "::" + test


def _failed_kills(root: Path, rel: str, data: dict[str, object]) -> tuple[int, int]:
    """(failed kill runs, of them in the writes log) from the summary's `failed_tests` and the writes log."""
    failed = data.get("failed_tests")
    if not isinstance(failed, list):
        return 0, 0
    kills = {_test_id(str(t)) for t in failed if "None" not in re.split(r"[\[\]-]", str(t))}
    log = rel.removesuffix(".summary.json") + ".writes.jsonl"
    writers: set[str] = set()
    if (root / log).is_file():
        for n, line in enumerate(read_text(root, log).splitlines(), 1):
            if not line.strip():
                continue
            try:
                writers.add(_test_id(str(json.loads(line)["test"])))
            except (json.JSONDecodeError, KeyError, TypeError) as exc:
                raise SiteSourceError(f"{log}: line {n} is not a writes row ({exc})") from exc
    return len(kills), len(kills & writers)


def load_kill_summaries(root: Path) -> list[KillSummary]:
    out = []
    for rel in rel_glob(root, "results/kill-matrix-*.summary.json"):
        data = read_object(root, rel)
        junit = rel.removesuffix(".summary.json") + ".xml"
        writes = data.get("github_write_tests")
        kills, controls = _opt_int(data, "kill_runs"), _opt_int(data, "control_runs")
        if (kills is None or controls is None) and (root / junit).is_file():
            kills, controls = junit_controls(read_text(root, junit), junit)
        legacy = LEGACY.get(rel, {})
        by_hand = []
        kill_writes = _opt_int(data, "kill_write_runs")
        if kill_writes is None and isinstance(legacy.get("kill_write_runs"), int):
            kill_writes = int(str(legacy["kill_write_runs"]))
            by_hand.append("kill_write_runs")
        failed_kills = _failed_kills(root, rel, data)
        version = _opt_str(data, "application_version")
        if version is None and isinstance(legacy.get("application_version"), str):
            version = str(legacy["application_version"])
            by_hand.append("application_version")
        out.append(
            KillSummary(
                file=rel,
                junit_file=junit if (root / junit).is_file() else None,
                cases=need_int(data, "cases", rel),
                repeats=need_int(data, "repeats", rel),
                tests=need_int(data, "tests", rel),
                passed=need_int(data, "passed", rel),
                failed=need_int(data, "failed", rel),
                duplicate_writes=need_int(data, "duplicate_writes", rel),
                github_write_tests=writes if isinstance(writes, int) else None,
                timings=_timings(data, rel),
                kill_runs=kills,
                control_runs=controls,
                kill_write_runs=kill_writes,
                kill_points=_opt_int(data, "kill_points") or _kill_points(data),
                application_version=version,
                commit=_opt_str(data, "commit"),
                by_hand=tuple(by_hand),
                failed_kill_runs=failed_kills[0],
                failed_kill_write_runs=failed_kills[1],
            )
        )
    if not out:
        raise SiteSourceError("results/: no kill-matrix-*.summary.json")
    return out
